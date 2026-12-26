/* Group chats (m20 §4.1): who is here, inviting people and bots, @ completion, replies, files
 * and live updates. Loaded after the first screen; app.js draws plain messages until then. */
const uuid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

const asksScope = (LIVE, S, cid) => (cid === 'g' ? LIVE.spaces?.[S.ws]?.hub_id : LIVE.rooms[cid]?.scope_id)?.includes('/domain:research/project:');
export function mountChat(host) {
  const { LIVE, S, WS, BOT, API, workspaceSave, esc, ic, av, toast, vModal, uiState, hhmm, load, save, stepped, lastLine,
    convId, fileMark, openDraft, loadMessages, reloadWorkspaces, renderAsst, renderSide } = host;
  const people = new Map();      // conversation id -> the last member list
  const replies = new Map();     // conversation id -> the message being answered
  const files = new Map();       // chat -> [{name, block}], for the next message
  const places = new Map(Object.entries(load('places.' + LIVE.uid, null) || {})); // chat -> the device block that goes with every message
  const input = document.getElementById('ask'), form = document.getElementById('composer');
  let invites = [], following = null, socket = null, retry = 0, retryTimer = null, hintTimer = null, stopped = false;

  const here = () => convId(S.ws, S.conv[S.ws]);
  const cidNow = () => S.conv[S.ws];
  const room = () => S.ws + ':' + cidNow();
  const isGroup = cid => cid === 'g' || !!LIVE.rooms[cid];
  const me = () => LIVE.me?.username || '';
  const say = (error, table = {}) => table[error?.status] || (error?.offline ? '网络断开，请稍后再试' : '没有成功，请重试');
  const letter = name => `<span class="av gray">${esc([...name][0]?.toUpperCase() || '?')}</span>`;
  const small = color => /^#[0-9a-f]{6}$/i.test(color || '') ? ` style="--bc:${color}"` : '';

  // Members ---------------------------------------------------------------------------------
  async function fetchPeople(id, force = false) {
    if (!id || !uuid.test(id)) return null;
    if (!force && people.has(id)) return people.get(id);
    const data = await API.get('/v1/conversations/' + id + '/members');
    if (!Array.isArray(data?.people)) throw Error();
    people.set(id, data);
    return data;
  }
  async function refreshPeople(force = true) {
    const id = here();
    if (!id || !isGroup(cidNow())) return;
    try { await fetchPeople(id, force) }
    catch {
      const box = document.querySelector('#asstInner [data-people]');
      if (box && id === here() && !people.has(id)) box.innerHTML = uiState('error', '成员没有加载出来', { action: '<button type="button" class="btn sm2" data-act="atab" data-t="people">重试</button>' });
      return;
    }
    if (id !== here()) return;
    if (S.atab === 'people') paintPeople(); else count();
  }
  const count = () => {
    const el = document.querySelector('#asstInner [data-people-count]'), data = people.get(here());
    if (el && data) el.textContent = data.people.length + data.people.reduce((n, p) => n + p.bots.length, 0);
  };
  const callName = (person, bot, data) => {
    const same = data.people.reduce((n, p) => n + p.bots.filter(b => b.name === bot.name).length, 0);
    return person.me || same === 1 ? bot.name : person.name + '/' + bot.name;
  };

  function paintPeople() {
    const box = document.querySelector('#asstInner [data-people]');
    if (!box) return;
    const id = here(), data = people.get(id);
    if (!id) { box.innerHTML = uiState('empty', '这个群还没有建立', { icon: 'users', hint: '先给工作面加一个 Bot，群聊会自动建立。' }); return }
    if (!data) { box.innerHTML = uiState('loading', '正在读取成员…', { lines: 4 }); return }
    count();
    const typing = box.contains(document.activeElement) && document.activeElement.name === 'username' ? document.activeElement.value : null;
    const mine = data.people.find(p => p.me), spare = LIVE.bots.filter(b => !mine?.bots.some(x => x.id === b.id));
    const workspaceGroup = cidNow() === 'g';
    const trusted = id => LIVE.bots.find(b => b.id === id)?.permission_mode?.preset === 'full_trust';
    const botChip = (person, bot) => `<span class="cvb"${small(bot.color)}>${person.me && LIVE.keyOf[bot.id] ? av(LIVE.keyOf[bot.id], 1) : `<i>${esc([...bot.name][0] || 'B')}</i>`}<span>${esc(bot.name)}</span>${
      person.me ? `<button type="button" class="${trusted(bot.id) ? 'on' : ''}" data-chat="trust" data-bot="${bot.id}" aria-pressed="${trusted(bot.id)}" aria-label="${esc(bot.name)} 操作放权" title="${trusted(bot.id) ? '已操作放权：做事不再问你，内容仍由你审；点击收回' : '操作放权：做事不再问你'}">${ic('shield', 12)}${trusted(bot.id) ? '操作放权' : ''}</button><button type="button" data-chat="bot-out" data-bot="${bot.id}" aria-label="把 ${esc(bot.name)} 移出群聊" title="移出群聊">${ic('x', 12)}</button>`
        : person.bots_open ? `<button type="button" data-chat="call" data-name="${esc(callName(person, bot, data))}" aria-label="提到 ${esc(bot.name)}" title="在输入框里提到它">${ic('at', 12)}</button>` : ''}</span>`;
    const row = person => `<li class="cvp"><div class="cvp1">${letter(person.name)}<span class="cvpt2"><b>${esc(person.name)}</b><small class="muted">${[person.role === 'host' ? '群主' : '成员', person.me ? '你' : ''].filter(Boolean).join(' · ')}</small></span>${
      person.me && !data.host ? '<button type="button" class="btn sm2" data-chat="leave">退出群聊</button>'
        : data.host && !person.me ? `<button type="button" class="btn sm2" data-chat="kick" data-user="${person.user_id}" data-name="${esc(person.name)}">移除</button>` : ''}</div>
      <div class="cvbs">${person.bots.map(b => botChip(person, b)).join('') || '<small class="muted">没有带 Bot</small>'}${
        person.me && spare.length ? `<select class="field cvadd" data-chat-add aria-label="加我的 Bot"><option value="">＋ 加我的 Bot</option>${spare.map(b => `<option value="${b.id}">${esc(b.name)}</option>`).join('')}</select>` : ''}</div>
      ${person.me ? (data.people.length > 1 ? `<label class="cvsw"><span><b>允许别人 @ 我的 Bot</b><small class="muted">他们的请求由你的 Bot 完成，用你的额度</small></span><span class="switch"><input type="checkbox" data-chat-open aria-label="允许别人 @ 我的 Bot" ${person.bots_open ? 'checked' : ''}><span></span></span></label>` : '')
        : person.bots.length && !person.bots_open ? '<small class="muted">对方还没有开放，暂时不能 @ 这些 Bot</small>' : ''}</li>`;
    box.innerHTML = `
      <div class="cvh"><b>${esc(data.title || '群聊')}</b>${data.host ? `<button type="button" class="iconbtn sm" data-chat="rename" aria-label="改群名" title="改群名">${ic('pen', 14)}</button>` : ''}</div>
      ${data.host ? `<section class="cvinv"><h4>邀请</h4>
        <form data-chat-invite><input class="field" name="username" aria-label="对方的用户名" placeholder="对方的用户名" autocomplete="off" minlength="3" maxlength="32" required><button class="btn primary sm2" type="submit">邀请</button></form>
        <button type="button" class="btn sm2" data-chat="link">${ic('link', 13)} 生成邀请链接</button><div data-chat-link></div>
        ${data.invitations.map(i => `<div class="cvw"><span>${i.invitee_name ? `等 <b>${esc(i.invitee_name)}</b> 接受` : `邀请链接 · 已用 ${i.uses}/${i.max_uses}`}<small class="muted"> · ${esc(until(i.expires_at))}</small></span><button type="button" class="link small" data-chat="revoke" data-id="${i.id}">撤回</button></div>`).join('')}
        <small class="muted">对方加入时可以带上自己的 Bot。</small></section>` : ''}
      <ul class="cvl" aria-label="群成员">${data.people.map(row).join('')}</ul>
      ${data.host && !workspaceGroup ? '<button type="button" class="btn sm2 danger" data-chat="close">关闭群聊</button>' : ''}`;
    if (typing !== null) { const field = box.querySelector('[name=username]'); if (field) { field.value = typing; field.focus() } }
  }
  const until = iso => { const h = Math.max(0, Math.round((new Date(iso) - Date.now()) / 3600000)); return h >= 48 ? Math.round(h / 24) + ' 天后过期' : h + ' 小时后过期' };

  async function setBots(change) {
    // The workspace's own group follows the workspace roster.
    const row = cidNow() === 'g' && LIVE.spaces?.[S.ws];
    if (row?.id) {
      const known = new Map(row.bots.map(b => [b.bot_id, b.primary]));
      await workspaceSave('PUT', '/' + row.id + '/bots', { if_version: row.version, bots: change(row.bot_ids).map(bot_id => ({ bot_id, primary: known.get(bot_id) ?? false })) });
      return refreshPeople();
    }
    const id = here(), chat = await API.get('/v1/conversations/' + id);
    await API.patch('/v1/conversations/' + id, { version: chat.version, bot_ids: change(chat.bot_ids) });
    await refreshPeople();
  }
  async function act(button) {
    const id = here(), what = button.dataset.chat;
    try {
      if (what === 'new') return newRoom();
      if (what === 'join') return join();
      if (what === 'invites') return showInvites();
      if (what === 'at') return startMention();
      if (what === 'attach') return pick();
      if (what === 'call') { S.atab = 'chat'; renderAsst(); return insert(button.dataset.name) }
      if (['toask', 'draft', 'trust', 'look'].includes(what)) { await needAsks(); return void await asks?.act(button) }
      if (what === 'show') return LIVE.acts?.open(button.dataset.id);
      if (what === 'unreply') { replies.delete(id); return extras() }
      if (what === 'place') return void place(places.get(room()));
      if (what === 'unplace') return put(null);
      if (what === 'file') { const m = find(button.closest('[data-m]').dataset.m), items = (m?.raw.content || []).filter(b => b.type === 'files').flatMap(b => b.items); return void LIVE.review('open', { device: button.dataset.device, path: button.dataset.path, items, bot: m?.raw.author_kind === 'bot' ? m.raw.author_id : null }) }
      if (what === 'lib') {
        const at = button.dataset.at, b = at === undefined ? files.get(room())?.[+button.dataset.i]?.block : find(button.closest('[data-m]').dataset.m)?.raw.content[+at];
        await needCards(); return void cards?.open(b);
      }
      if (what === 'change') { await needOwn(); return mine?.change(button.dataset.id) }
      if (what === 'unfile') { files.get(room())?.splice(+button.dataset.i, 1); return extras() }
      if (what === 'reply') return reply(button.dataset.id);
      if (what === 'copy') { await navigator.clipboard.writeText(find(button.dataset.id)?.text || ''); return toast('已复制') }
      if (what === 'redact') {
        if (!confirm('撤回这条消息？群里所有人都不再看到内容。')) return;
        await API.req('DELETE', '/v1/messages/' + button.dataset.id);
        await needOwn(); mine?.amend(id, { id: button.dataset.id, status: 'redacted', content: [] });
        return void loadMessages(S.ws, cidNow());
      }
      if (what === 'older') {
        const ws = S.ws, cid = cidNow(), box = document.getElementById('abody'), first = box.querySelector('[data-m]'), top = first?.getBoundingClientRect().top;
        button.disabled = true;
        await needOwn();
        if (!await mine.older(id, 40)) { button.replaceWith(Object.assign(document.createElement('small'), { className: 'muted', textContent: '没有更早的消息了' })); return }
        await loadMessages(ws, cid);
        // The message that was on top stays where it was.
        if (first?.isConnected) box.scrollTop += first.getBoundingClientRect().top - top;
        return;
      }
      // An option of a question kept as words: the answer is a reply.
      if (what === 'tell') {
        button.closest('.cvq').querySelectorAll('button').forEach(b => { b.disabled = true });
        try { await API.post('/v1/conversations/' + id + '/messages', { content: [{ type: 'text', text: button.dataset.option }], reply_to: button.dataset.id }); asks?.close(button.dataset.id) }
        finally { button.closest('.cvq')?.querySelectorAll('button').forEach(b => { b.disabled = false }) }
        return void loadMessages(S.ws, cidNow());
      }
      if (what === 'choose') {
        const box = button.closest('.cvq');
        box.querySelectorAll('button').forEach(b => { b.disabled = true });
        try { await stepped(() => API.post('/v1/messages/' + button.dataset.id + '/choose', { option_id: button.dataset.option })) }
        catch (error) {
          box.querySelectorAll('button').forEach(b => { b.disabled = false });
          const perm = button.closest('.cvpm'), away = perm && error.details?.reason;
          if (error.status === 409 && !away) asks?.close(button.dataset.id);
          if (perm && error.code !== 'cancelled') { toast(LIVE.permTrouble(error)); return void loadMessages(S.ws, cidNow()) }
          if (error.code !== 'cancelled') toast(say(error, { 409: '这个问题已经处理过了', 404: '这个问题已经失效' }));
        }
        return void loadMessages(S.ws, cidNow());
      }
      if (!id) return;
      if (what === 'rename') return await rename(id);
      if (what === 'link') return await link(id, button);
      if (what === 'revoke') { await API.req('DELETE', '/v1/conversation-invitations/' + button.dataset.id); return await refreshPeople() }
      if (what === 'bot-out') return await setBots(ids => ids.filter(x => x !== button.dataset.bot));
      if (what === 'kick') {
        if (!confirm(`把 ${button.dataset.name} 移出群聊？对方会保留到目前为止的消息。`)) return;
        await API.req('DELETE', `/v1/conversations/${id}/members/${button.dataset.user}`);
        return await refreshPeople();
      }
      if (what === 'leave' || what === 'close') return await leave(id);
    } catch (error) {
      toast(say(error, { 404: '已经不在了，请刷新', 409: '内容刚刚变过，请再试一次', 422: '这个操作不可用' }));
      void refreshPeople();
    }
  }
  // For the open chat and for any row in the sidebar.
  async function leave(id) {
    const { host } = await fetchPeople(id, true);
    if (!confirm(host ? '关闭这个群聊？所有人都不能再发消息。' : '退出这个群聊？之后的消息你不会再收到。')) return;
    if (!host) await API.req('DELETE', `/v1/conversations/${id}/members/${LIVE.uid}`);
    else { const chat = await API.get('/v1/conversations/' + id); await API.patch('/v1/conversations/' + id, { version: chat.version, archived: true }) }
    if (id === here()) { S.conv[S.ws] = 'g'; S.atab = 'chat' }
    people.delete(id);
    await reloadWorkspaces();
    toast(host ? '群聊已关闭' : '已退出群聊');
  }
  async function rename(id) {
    if (!(await fetchPeople(id, true)).host) return toast('只有群主能改群名');
    vModal('改群名', `<label>群名<input class="field" name="title" required maxlength="80" value="${esc(people.get(id)?.title || '')}"></label>`, '保存', async f => {
      try {
        const chat = await API.get('/v1/conversations/' + id);
        await API.patch('/v1/conversations/' + id, { version: chat.version, title: f.elements.title.value.trim() });
      } catch (error) { throw Error(say(error, { 409: '群名刚刚变过，请再试一次', 422: '请换一个名字' })) }
      await reloadWorkspaces(); await refreshPeople();
    }, 'chat-rename');
  }
  async function link(id, button) {
    button.disabled = true;
    try {
      const made = await API.post(`/v1/conversations/${id}/invitations`, { max_uses: 10, ttl_hours: 168 });
      await fetchPeople(id, true);
      if (id !== here()) return;
      paintPeople();
      const url = location.origin + '/studio/#join=' + encodeURIComponent(made.code), box = document.querySelector('#asstInner [data-chat-link]');
      if (!box) return;
      box.innerHTML = `<div class="cvlink"><input class="field" readonly aria-label="邀请链接" value="${esc(url)}"><button type="button" class="btn sm2">复制</button><small class="muted">链接只显示这一次，7 天内最多 10 人使用。</small></div>`;
      box.querySelector('button').onclick = async () => { box.querySelector('input').select(); await navigator.clipboard.writeText(url).then(() => toast('链接已复制'), () => toast('请手动复制')) };
    } finally { button.disabled = false }
  }

  // New chats and joining -------------------------------------------------------------------
  // Bots are picked by face; those of this workspace come first.
  function botPicks(on = []) {
    if (!LIVE.bots.length) return '';
    const near = new Set(LIVE.spaces?.[S.ws]?.bot_ids || []);
    const face = b => LIVE.keyOf[b.id] ? av(LIVE.keyOf[b.id], 1).replace(/ data-studio-bot="[^"]*"/, '') : letter(b.name);
    const tile = b => `<label class="cvpk"><input type="checkbox" name="bot" value="${b.id}" aria-label="${esc(b.name)}" ${on.includes(b.id) ? 'checked' : ''}>${face(b)}<span>${esc(b.name)}</span><i>${ic('check', 12, 2.5)}</i></label>`;
    const part = (name, rows) => rows.length ? `${name ? `<p>${name}</p>` : ''}<div>${rows.map(tile).join('')}</div>` : '';
    const mine = LIVE.bots.filter(b => near.has(b.id)), rest = LIVE.bots.filter(b => !near.has(b.id));
    return `<fieldset class="cvpick"><legend>我的 Bot <em data-picked></em></legend><button type="button" class="link small" data-pick-all></button>${
      mine.length && rest.length ? part('这个工作面', mine) + part('其他', rest) : part('', LIVE.bots)}</fieldset>`;
  }
  function pickable(modal, changed) {
    const boxes = [...modal.querySelectorAll('[name=bot]')], all = modal.querySelector('[data-pick-all]');
    if (!all) return;
    const count = () => {
      const n = boxes.filter(b => b.checked).length;
      modal.querySelector('[data-picked]').textContent = n ? `已选 ${n}` : '可以不选';
      all.textContent = n ? '清空' : '全选';
      changed?.();
    };
    all.onclick = () => { const to = !boxes.some(b => b.checked); boxes.forEach((b, i) => { b.checked = to && i < 20 }); count() };
    modal.querySelector('.cvpick').addEventListener('change', count);
    count();
  }
  const picked = f => [...f.querySelectorAll('[name=bot]:checked')].map(x => x.value).slice(0, 20);
  async function open(id, tab = 'chat') {
    await reloadWorkspaces();
    const cid = 'r' + id.replaceAll('-', '');
    const target = LIVE.rooms[cid] ? cid : Object.keys(LIVE.group).includes(S.ws) && LIVE.group[S.ws] === id ? 'g' : null;
    if (!target || !WS[S.ws].convs.some(c => c.id === target)) return;
    S.conv[S.ws] = target; S.asst = true; S.atab = tab;
    renderSide(); renderAsst(); void loadMessages(S.ws, target);
  }
  // Without a name the chat is called after its bots.
  const nameFor = (f, own = f.elements.title.value.trim()) => own || picked(f).map(id => LIVE.bots.find(b => b.id === id).name).slice(0, 3).join('、').slice(0, 80) || '新群聊';
  function newRoom(title = '') {
    const space = LIVE.spaces?.[S.ws];
    let made = null;
    const modal = vModal('新建群聊', `<label>群名<input class="field" name="title" maxlength="80" value="${esc(title)}"></label>
      ${botPicks(space?.bot_ids || [])}
      <label><span>邀请其他人 <small class="muted">选填，建好后也能邀请</small></span><input class="field" name="people" autocomplete="off" placeholder="输入用户名，多个用逗号隔开"></label>
      ${space?.hub_id ? `<label class="cvsw"><span>只放在「${esc(space.title)}」工作面<small class="muted">关闭后，所有工作面都能看到这个群</small></span><span class="switch"><input type="checkbox" name="here" checked aria-label="放在当前工作面"><span></span></span></label>` : ''}`, '建群', async f => {
      const names = f.elements.people.value.split(/[,，、\s]+/).filter(Boolean), submit = f.querySelector('[type=submit]');
      submit.disabled = true;
      try {
        made ??= await API.post('/v1/conversations', { kind: 'group', title: nameFor(f), bot_ids: picked(f), scope_id: f.elements.here?.checked ? space.hub_id : null });
        const missing = [];
        for (const username of names) await API.post(`/v1/conversations/${made.id}/invitations`, { username }).catch(error => { if (error.status !== 409) missing.push(username) });
        await open(made.id, 'people');
        toast(missing.length ? '群已建好，没找到用户：' + missing.join('、') : names.length ? '群已建好，已发出邀请' : '群已建好');
      } catch (error) { throw Error(say(error, { 422: '请检查群名', 404: '选中的 Bot 或工作面已变化，请刷新' })) }
      finally { submit.disabled = false }
    }, 'chat-new'), form = modal.querySelector('form');
    pickable(modal, () => { form.elements.title.placeholder = '不填就叫「' + nameFor(form, '') + '」' });
  }
  const bring = () => `${botPicks()}<label class="cvsw"><span>允许群里的人 @ 它们<small class="muted">请求由你的 Bot 完成，用你的额度；之后可以在成员里关掉</small></span><span class="switch"><input type="checkbox" name="open" checked aria-label="允许群里的人 @ 它们"><span></span></span></label>`;
  const brought = f => { const bot_ids = picked(f); return { bot_ids, bots_open: bot_ids.length > 0 && f.elements.open.checked } };
  const joinError = error => Error(say(error, { 404: '邀请已失效、用完或撤回，请对方重新邀请', 409: '群已满员，或尝试次数过多，请稍后再试', 422: '请重新选择要带的 Bot' }));
  function join(code = '') {
    pickable(vModal('用邀请加入群聊', `<label>邀请链接或邀请码<input class="field" name="code" required maxlength="300" autocomplete="off" value="${esc(code)}"></label>${bring()}`, '加入', async f => {
      const raw = f.elements.code.value.trim(), found = /#join=([^&\s]+)/.exec(raw);
      let reply;
      try { reply = await API.post('/v1/conversation-invitations/accept', { code: found ? decodeURIComponent(found[1]) : raw, ...brought(f) }) } catch (error) { throw joinError(error) }
      await open(reply.conversation_id, 'people'); toast('已加入群聊');
    }, 'chat-join'));
  }
  function showInvites() {
    const next = invites[0];
    if (!next) return toast('没有待处理的邀请');
    const modal = vModal('群聊邀请', `<p style="margin:0"><b>${esc(next.host_name)}</b> 邀请你加入「${esc(next.title)}」</p>${bring()}<button type="button" class="link small" data-decline style="align-self:flex-start">拒绝邀请</button>`, '加入', async f => {
      let reply;
      try { reply = await API.post(`/v1/conversation-invitations/${next.id}/accept`, brought(f)) } catch (error) { throw joinError(error) }
      invites = invites.filter(i => i !== next); LIVE.invites = invites.length;
      await open(reply.conversation_id); toast('已加入群聊');
    }, 'chat-invite');
    pickable(modal);
    modal.querySelector('[data-decline]').onclick = async () => {
      try { await API.post(`/v1/conversation-invitations/${next.id}/decline`) } catch (error) { if (error.status !== 404) return toast(say(error)) }
      modal.remove(); invites = invites.filter(i => i !== next); LIVE.invites = invites.length; renderSide();
    };
  }

  // Messages --------------------------------------------------------------------------------
  const find = id => id && S.msgs[S.ws]?.[cidNow()]?.find(m => m.id === id);
  const atFaces = new Map();
  const names = () => {
    // Every name comes with a face: a bot's own, another person's bot, or a person.
    const data = people.get(here()), known = new Set(), add = (name, face) => { const k = esc(name).toLowerCase(); known.add(name); if (!atFaces.has(k)) atFaces.set(k, face) };
    const botFace = b => LIVE.keyOf[b.id] ? av(LIVE.keyOf[b.id], 1) : `<span class="av sm gray">${LIVE.face()}</span>`;
    atFaces.clear();
    for (const b of LIVE.bots) add(b.name, botFace(b));
    for (const p of data?.people || []) { add(p.name, `<span class="av sm gray">${ic('users', 11)}</span>`); for (const b of p.bots) { add(b.name, botFace(b)); add(p.name + '/' + b.name, botFace(b)) } }
    return [...known].filter(Boolean).sort((a, b) => b.length - a.length).map(n => esc(n).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  };
  // A path in a bot's words opens the file: one it changed, or a full path on the device it works on.
  const PATH = /^(?:~?\/|[A-Za-z]:[\\/])[^\n]*?[^\s\\/]\.\w{1,8}$/;
  const tail = path => path.split(/[\\/]/).pop();
  const fileLink = (device, path, label) => `<button type="button" class="cvfl" data-chat="file" data-device="${device}" data-path="${esc(path)}" title="${esc(path)}">${fileMark(tail(path))}<span>${esc(label)}</span></button>`;
  function filesOf(m) {
    const r = m.raw, own = LIVE.bots.find(b => b.id === r.author_id);
    if (r.author_kind !== 'bot' || !own) return () => '';
    const items = (r.content || []).filter(b => b.type === 'files').flatMap(b => b.items), rows = S.msgs[S.ws]?.[cidNow()] || [];
    const asked = rows.slice(0, rows.indexOf(m)).findLast(x => x.me)?.raw?.content?.find(b => b.type === 'device'), home = asked?.device_id || own.runtime?.device_id || own.home_device;
    return raw => {
      const path = raw.replace(/(?::\d+(?:[-:]\d+)?|#L\d+(?:-L?\d+)?)$/, ''), plain = path.replaceAll('\\', '/');
      const hit = path.length > 2 && items.find(i => { const full = i.path.replaceAll('\\', '/'); return full === plain || full.endsWith('/' + plain.replace(/^\.\//, '')) });
      return hit ? [hit.device_id, hit.path] : home && PATH.test(path) && path[0] !== '~' ? [home, path] : null;
    };
  }
  let mine = null;
  const needOwn = () => mine || need('own', async () => { mine = (await import('/studio/chat-own.js?v=__OWN_TAG__')).mountOwn({ LIVE, S, API, esc, toast, here, cidNow, rows: () => S.msgs[S.ws]?.[cidNow()], find, redraw: () => renderAsst(), reload: loadMessages }) });
  const editing = id => mine?.editing(id);
  const linked = () => LIVE.oldest[here()] || S.msgs[S.ws]?.[cidNow()]?.filter(m => m.me).length > 1;
  // Two parts come when a chat first needs them: Markdown, and what waits for the owner (approvals, drafts, notes).
  let markdown = null, asks = null;
  const fetching = new Map();
  const need = (name, run) => { if (!fetching.has(name)) fetching.set(name, run().then(() => { renderAsst(); document.dispatchEvent(new Event('mantle:chat-parts')) }, () => { setTimeout(() => fetching.delete(name), 5000) })); return fetching.get(name) };
  const needAsks = () => asks || need('asks', async () => {
    const m = await import('/studio/chat-asks.js?v=__ASKS_TAG__');
    asks = m.mountAsks({ LIVE, S, WS, BOT, API, esc, ic, form, uuid, cidNow, loadMessages, openDraft, toast, vModal, stepped, rich });
    void asks.loadDrafts();
  });
  // A text file sent along is a code block that carries its name; code a bot wrote carries only a language.
  let cards = null;
  const isFile = b => /\.[a-z0-9]{1,8}$/i.test(b.language || '');
  const needCards = () => cards || need('cards', async () => { cards = (await fileParts()).mountCards({ API, LIVE, esc, ic, fileMark, uuid, toast, redraw: () => { renderAsst(); document.dispatchEvent(new Event('mantle:chat-parts')) } }) });
  const MARKS = /[`*|#$~>\[]|^\s*(?:[-+]|\d+[.)])\s|^\s*-{3}/m;
  function rich(text, list, link = () => null) {
    const at = list.length && new RegExp('[@＠](?:' + list.join('|') + ')', 'gi');
    const names = html => at ? html.replace(at, m => `<span class="cvat">${atFaces.get(m.slice(1).toLowerCase()) || ''}${m}</span>`) : html;
    if (MARKS.test(text)) {
      if (markdown) return markdown(text.trim(), { has: () => false, names, open: (path, label) => { const to = link(path); return to && fileLink(...to, label) } });
      need('markdown', async () => { markdown = (await import('/studio/chat-markdown.js?v=__CHAT_MD_TAG__')).chatMarkdown({ esc, mathReady: () => renderAsst() }) });
    }
    return text.trim() ? `<p>${names(esc(text.trim()))}</p>` : '';
  }
  const zh = text => { if (asks) return asks.zh(text); needAsks(); return text };
  const question = text => { if (asks) return asks.question(text); needAsks(); return `<p>${esc(text)}</p>` };
  const isAsk = m => m?.raw && m.raw.status !== 'redacted' && m.raw.content?.some(b => b.type === 'choice' && b.options?.some(o => o.id === 'once'));
  // In a project's chat a draft may be waiting even when nothing was asked.
  function tray() {
    if (asks) return asks.tray();
    if (LIVE.on && (asksScope(LIVE, S, cidNow()) || S.msgs[S.ws]?.[cidNow()]?.some(isAsk) || S.tasks.some(t => t.ask && t.conv === here()))) needAsks();
  }
  const count1 = i => i.added === undefined ? '' : `<em>${[i.added && `<b>+${i.added}</b>`, i.removed && `<s>−${i.removed}</s>`].filter(Boolean).join(' ')}</em>`;
  const placed = b => `${LIVE.dev(b.device_id, b.name || '设备')}${b.path ? ` · ${esc(b.path)}` : ''}`;
  const unfolded = new Set();
  document.addEventListener('toggle', e => { const id = e.target.dataset?.changes; if (id) unfolded[e.target.open ? 'add' : 'delete'](id) }, true);
  function changed(m, b) {
    const row = i => `<li><button type="button" data-chat="file" data-device="${i.device_id}" data-path="${esc(i.path)}" title="${esc(i.path)}">${fileMark(tail(i.path))}<span class="cvpt2"><b>${esc(tail(i.path))}</b><small>${esc(i.path.slice(0, -tail(i.path).length).replace(/(.)[\\/]$/, '$1'))}</small></span>${i.op === 'edit' ? '' : `<i class="${i.op}">${i.op === 'create' ? '新建' : '删除'}</i>`}${count1(i)}</button></li>`;
    const all = b.items.filter(i => i.added !== undefined), sum = all.length && { added: all.reduce((n, i) => n + i.added, 0), removed: all.reduce((n, i) => n + i.removed, 0) };
    // One or two files are named; more stay behind one line, so a long list never fills the chat.
    if (b.items.length < 3) return `<div class="cvch"><ul>${b.items.map(row).join('')}</ul></div>`;
    return `<details class="cvch" data-changes="${m.id}"${unfolded.has(String(m.id)) ? ' open' : ''}><summary>${ic('pen', 13)}<span>改了 ${b.items.length} 个文件</span>${sum ? count1(sum) : ''}${ic('caret', 12, 2)}</summary><ul>${b.items.map(row).join('')}</ul></details>`;
  }
  function block(m, b, list, link) {
    if (b.type === 'text') return rich(b.text, list, link);
    if (b.type === 'files') return changed(m, b);
    if (b.type === 'device') return `<p class="cvpl">${placed(b)}</p>`;
    if (b.type === 'file') return `<div class="cvfr">${fileLink(b.device_id, b.path, tail(b.path))}${b.at ? `<small>${esc(b.at)}</small>` : ''}${b.quote ? `<q>${esc(b.quote.slice(0, 160))}</q>` : ''}${b.note ? `<p>${esc(b.note)}</p>` : ''}</div>`;
    if (b.type === 'attachment' || b.type === 'code' && isFile(b)) return cards ? cards.html(b, m.raw.content.indexOf(b)) : (void needCards(), `<div class="cvfc" aria-busy="true">${fileMark(b.language || '')}<span class="cvfn"><b>${esc(b.language || '正在读取…')}</b><small>&nbsp;</small></span></div>`);
    if (b.type === 'code') return `<details class="cvf" ${b.text.length < 400 ? 'open' : ''}><summary>${ic('code', 13)} ${esc(b.language || '代码')}</summary><pre>${esc(b.text)}</pre></details>`;
    if (b.type === 'notice') return `<p class="cvnote ${b.level === 'error' ? 'bad' : ''}">${esc(zh(b.text))}</p>`;
    if (b.type === 'ref') return b.display ? `<p>${esc(b.display)}</p>` : '';
    if (b.type === 'choice' && b.question_id === 'question' && asks) return asks.card(m);
    if (b.type === 'choice') return `<div class="cvq">${question(b.prompt)}${b.existing_text ? `<small class="muted">原来：${esc(b.existing_text)}<br>现在：${esc(b.proposed_text || '')}</small>` : ''}<div>${(b.options || []).map(o =>
      `<button type="button" class="btn sm2 ${b.answered === o.id ? 'primary' : ''}" data-chat="choose" data-id="${m.id}" data-option="${esc(o.id)}" ${b.answered || b.memory_question === 'closed' ? 'disabled' : ''}>${esc(zh(o.label))}</button>`).join('')}</div></div>`;
    return '';
  }
  function message(m) {
    const r = m.raw, mine = m.me, list = names();
    const own = LIVE.keyOf[r.author_id];
    const who = mine ? '你' : m.name || BOT[own]?.n || (r.author_kind === 'system' ? 'Mantle' : 'Bot');
    if (r.status === 'redacted') return `<div class="cvgone">${esc(who)} 撤回了一条消息</div>`;
    const parent = r.reply_to && find(r.reply_to), ask = asks ? asks.asking(m) : isAsk(m);
    if (ask) { if (asks) return asks.line(m, ask); needAsks(); return '' }
    // The line of the approval already tells how it was decided.
    if (asks?.asking(parent)?.answered && r.content?.length === 1 && r.content[0].type === 'notice' && /^(Approved|Denied)\b/.test(r.content[0].text)) return '';
    const quote = parent && parent.raw?.status !== 'redacted' ? `<div class="cvre">${esc((parent.me ? '你' : parent.name || BOT[parent.by]?.n || '') + '：' + parent.text.slice(0, 60))}</div>` : '';
    const changing = m.me && editing(m.id);
    const link = filesOf(m), body = (changing ? `<div data-own-slot="${m.id}"></div>` : '') + (r.content || []).filter(b => !changing || b.type !== 'text').map(b => block(m, b, list, link)).join('') + (r.status === 'streaming' ? LIVE.acts?.busy(r) || '<span class="cvdots" role="status" aria-label="正在回复"></span>' : r.status === 'failed' ? '<p class="cvnote bad">回复中断了，可以再问一次。</p>' : '');
    const tools = r.status === 'complete' && r.author_kind !== 'system' ? `<div class="cvt"><button type="button" data-chat="reply" data-id="${m.id}">回复</button><button type="button" data-chat="copy" data-id="${m.id}">复制</button>${mine && !changing && !r.provenance?.import_job_id ? `<button type="button" data-chat="change" data-id="${m.id}">修改</button>` : ''}${mine ? `<button type="button" data-chat="redact" data-id="${m.id}">撤回</button>` : ''}</div>` : '';
    const changed = r.edited_at && r.author_kind === 'user' ? `<small class="cvch1" title="${esc(new Date(r.edited_at).toLocaleString('zh-CN'))}">已修改</small>` : '';
    if (mine) return `<div class="cvm${changing ? ' changing' : ''}" data-m="${m.id}"><div class="mine">${quote}${body}</div>${m.sent || ''}${changed}${tools}</div>`;
    const badge = m.of && r.author_kind === 'bot' ? `<small class="muted">${esc(m.of)} 的 Bot</small>` : '';
    const face = own ? av(own) : r.author_kind === 'system' ? av('g') : r.author_kind === 'bot' ? `<span class="av gray">${LIVE.face()}</span>` : letter(who);
    return `<div class="msg cvo" data-m="${m.id}">${face}<div class="b"><div class="h"><b>${esc(who)}</b>${badge} ${m.t || ''} ${changed}</div>${m.why ? LIVE.acts.whyHtml(m.why) : ''}${quote}${body}${tools}</div></div>`;
  }
  function reply(id) { replies.set(here(), id); extras(); input.focus() }

  // Composer --------------------------------------------------------------------------------
  Object.assign(LIVE, { chatId: here, toast, reload: () => loadMessages(S.ws, cidNow()) });
  function extras() {
    tray(); LIVE.acts?.strip(); if (mine) mine.draw(); else if (linked()) void needOwn();
    let box = document.getElementById('askExtras');
    if (!box) { box = document.createElement('div'); box.id = 'askExtras'; form.prepend(box) }
    count();
    const parent = find(replies.get(here())), list = files.get(room()) || [], spot = places.get(room());
    box.innerHTML = (parent ? `<span class="cvx">回复 ${esc((parent.me ? '你' : parent.name || BOT[parent.by]?.n || '') + '：' + parent.text.slice(0, 30))}<button type="button" data-chat="unreply" aria-label="取消回复">${ic('x', 12)}</button></span>` : '') +
      (spot ? `<span class="cvx on"><button type="button" class="cvpt" data-chat="place" title="换文件夹">${placed(spot)}</button><button type="button" data-chat="unplace" aria-label="不再指定设备">${ic('x', 12)}</button></span>` : '') +
      list.map((f, i) => `<span class="cvx">${fileMark(f.name)} ${['attachment', 'code'].includes(f.block?.type) ? `<button type="button" class="cvpt" data-chat="lib" data-i="${i}" title="预览">${esc(f.name)}</button>` : esc(f.name)}${f.block ? '' : ' · ' + esc(f.state)}<button type="button" data-chat="unfile" data-i="${i}" aria-label="去掉 ${esc(f.name)}">${ic('x', 12)}</button></span>`).join('');
    box.hidden = !box.innerHTML;
  }
  function outgoing(id) {
    const key = room(), list = [...(files.get(key) || [])], answer = replies.get(id), spot = places.get(key);
    if (list.some(f => !f.block)) throw Object.assign(Error(), { code: 'uploading' });
    return { content: [...list.map(f => f.block), ...(spot ? [spot] : [])], ...(answer ? { reply_to: answer } : {}), ...LIVE.acts?.apart(id), done(sentId) {
      LIVE.acts?.sentOff(sentId);
      const left = files.get(key)?.filter(f => !list.includes(f));
      if (left?.length) files.set(key, left); else files.delete(key);
      if (replies.get(id) === answer) replies.delete(id);
      if (key === room()) extras();
    } };
  }
  function pick() {
    const chooser = Object.assign(document.createElement('input'), { type: 'file', multiple: true });
    const id = room();
    chooser.onchange = () => add([...chooser.files], [], id);
    chooser.click();
  }
  // Chosen, dropped or pasted: the same way in (chat-files.js).
  const fileParts = () => import('/studio/chat-files.js?v=__CHAT_FILES_TAG__'), inFiles = () => fileParts().then(m => m.mountFiles({ LIVE, API, files, room, extras, toast, uuid, input }));
  let given = null;
  const add = (...a) => (given ??= inFiles()).then(f => f.add(...a), () => { given = null; toast('没有附上，请重试') });
  function take(d, on, target) {
    const box = document.getElementById('asst'), chat = S.asst && S.atab === 'chat' && box.contains(target);
    if (on === 'dragover') d.dropEffect = chat ? 'copy' : 'none';
    box.classList.toggle('dropping', chat && on === 'dragover');
    if (chat && on !== 'dragover') void add([...d.files], [...d.items].map(i => !!i.webkitGetAsEntry?.()?.isDirectory), room());
  }
  document.addEventListener('dragleave', e => { if (!e.relatedTarget) document.getElementById('asst').classList.remove('dropping') });

  // @ completion ----------------------------------------------------------------------------
  let options = [], chosen = 0, machines = null, machinesAt = 0;
  const popup = Object.assign(document.createElement('div'), { id: 'askAt', className: 'cvmenu cvpop', hidden: true });
  popup.setAttribute('role', 'listbox'); popup.setAttribute('aria-label', '提到谁');
  form.appendChild(popup);
  // The same rule as the server: an e-mail address is not a mention.
  const partial = () => /(?<![A-Za-z0-9._%+@＠-])[@＠]([^\s@＠]*)$/.exec(input.value.slice(0, input.selectionStart ?? input.value.length));
  // Devices a message can send the work to: in a chat with one bot, those it may use.
  const only = () => isGroup(cidNow()) ? null : LIVE.bots.find(b => b.id === LIVE.idOf[cidNow()]);
  async function fetchMachines() {
    if (machinesAt > Date.now() - 30000) return false;
    machinesAt = Date.now();
    machines = (await API.get('/v1/devices')).items.filter(d => !d.shared_by && !d.revoked_at).sort((a, b) => (b.status === 'online') - (a.status === 'online'));
    return true;
  }
  function deviceOptions() {
    const allowed = only()?.allowed_devices || [];
    return (machines || []).filter(d => !allowed.length || allowed.includes(d.id)).map(d => ({ name: d.name, note: d.status === 'online' ? '' : '离线', device: d }));
  }
  function put(spot) {
    if (spot) places.set(room(), spot); else places.delete(room());
    save('places.' + LIVE.uid, Object.fromEntries([...places].slice(-50))); extras(); input.focus();
  }
  async function place(spot) {
    const key = room(), runs = only()?.runtime, elsewhere = runs?.device_id && runs.device_id !== spot.device_id;
    // A local agent has its own folder on its own device; anywhere else it needs to be told one.
    const path = await LIVE.pick({ device: spot.device_id, name: spot.name, start: spot.path || (runs?.device_id === spot.device_id ? runs.cwd : ''), usual: elsewhere ? '' : runs?.device_id ? '用它平时的文件夹' : '不指定文件夹' });
    if (path === null || key !== room()) return;
    put({ type: 'device', device_id: spot.device_id, name: spot.name, ...(path ? { path } : {}) });
  }
  function choose(o) {
    if (!o.device) return insert(o.put || o.name);
    const typed = partial(), at = input.selectionStart ?? input.value.length;
    if (typed) input.setRangeText('', at - typed[0].length, at, 'end');
    options = []; paintOptions();
    if (o.device.status !== 'online') return toast('「' + o.name + '」离线，上线后再选');
    void place({ device_id: o.device.id, name: o.name });
  }
  function candidates() {
    const data = people.get(here()), slug = id => LIVE.bots.find(b => b.id === id)?.slug || '';
    const list = [];
    if (!isGroup(cidNow())) return deviceOptions();
    if (!data) for (const k of WS[S.ws].convs.find(c => c.id === cidNow())?.members || []) list.push({ name: BOT[k].n, note: '我的 Bot', key: k, slug: slug(LIVE.idOf[k]) });
    else for (const p of [...data.people].sort((a, b) => b.me - a.me)) {
      for (const b of p.bots) if (p.me || p.bots_open) list.push({ name: callName(p, b, data), note: p.me ? '我的 Bot' : p.name + ' 的 Bot', key: p.me ? LIVE.keyOf[b.id] : null, slug: p.me ? slug(b.id) : '' });
      if (!p.me) list.push({ name: p.name, note: '成员', key: null });
    }
    // Two of my bots with one name: only the slug tells the server which.
    for (const c of list) if (c.slug && list.some(o => o !== c && o.slug && o.name === c.name)) Object.assign(c, { put: c.slug, note: c.slug });
    // With other people here a bot runs only when it is named, so everyone at once is for my own groups.
    if (!(data?.people.length > 1) && list.length > 1) list.push({ name: '所有人', note: `${list.length} 个 Bot 都会运行`, key: null });
    return [...list, ...deviceOptions()];
  }
  function suggest() {
    const typed = S.atab === 'chat' ? partial() : null, word = typed?.[1].toLowerCase();
    const found = typed ? candidates().filter(c => c.name.toLowerCase().includes(word) || c.slug?.toLowerCase().startsWith(word)) : [];
    // Each kind has room of its own: many bots must not push the devices out.
    options = [...found.filter(c => !c.device).slice(0, 12), ...found.filter(c => c.device).slice(0, 12)];
    if (typed) void fetchMachines().then(fresh => fresh && suggest(), () => {});
    if (options.length === 1 && !options[0].device && options[0].name.toLowerCase() === word) options = [];
    chosen = 0; paintOptions();
  }
  function paintOptions() {
    popup.hidden = !options.length;
    const row = (o, i) => `<button type="button" role="option" id="askAt${i}" aria-selected="${i === chosen}" data-at="${i}">${o.device ? `<span class="cvdv dvh${o.device.status === 'online' ? '' : ' off'}" style="--h:${LIVE.hue(o.device.id)}">${ic('monitor', 14)}</span>` : o.key ? av(o.key, 1).replace(/ data-studio-bot="[^"]*"/, '') : letter(o.name)}<b>${esc(o.name)}</b>${o.note ? `<small class="muted">${esc(o.note)}</small>` : ''}</button>`;
    const rows = options.map(row), who = options.filter(o => !o.device).length;
    popup.innerHTML = (who ? `<div class="cvwho">${rows.slice(0, who).join('')}</div>` : '') + (rows[who] ? `<div class="cvwhere"><small class="muted">在哪台设备上做</small>${rows.slice(who).join('')}</div>` : '');
    popup.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' });
    if (options.length) input.setAttribute('aria-activedescendant', 'askAt' + chosen); else input.removeAttribute('aria-activedescendant');
  }
  function insert(name) {
    const at = input.selectionStart ?? input.value.length, typed = partial(), from = typed ? at - typed[0].length : at;
    const before = input.value.slice(0, from), text = (!typed && before && !/\s$/.test(before) ? ' ' : '') + '@' + name + ' ';
    input.value = before + text + input.value.slice(at);
    input.focus(); input.setSelectionRange(from + text.length, from + text.length);
    options = []; paintOptions(); LIVE.acts?.named();
  }
  async function invite(name) {
    if (!name) return document.querySelector('#asstInner [data-chat-invite] input')?.focus();
    const id = here(), field = () => document.querySelector('#asstInner [data-chat-invite] input');
    await fetchPeople(id, true); paintPeople();
    if (!field()) return toast('只有群主能邀请');
    field().value = name; field().form.requestSubmit();
  }
  function startMention() {
    input.focus();
    if (!partial()) { const at = input.selectionStart ?? input.value.length; input.setRangeText((at && !/\s$/.test(input.value.slice(0, at)) ? ' ' : '') + '@', at, at, 'end') }
    if (!isGroup(cidNow())) return suggest();
    void fetchPeople(here()).catch(() => {}).then(suggest); suggest();
  }
  input.addEventListener('input', suggest);
  input.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== input) { options = []; paintOptions() } }, 150));
  input.addEventListener('keydown', event => {
    if (!options.length || event.isComposing) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') chosen = (chosen + (event.key === 'ArrowDown' ? 1 : options.length - 1)) % options.length;
    else if (event.key === 'Enter' || event.key === 'Tab') { event.preventDefault(); return choose(options[chosen]) }
    else if (event.key === 'Escape') options = [];
    else return;
    event.preventDefault(); paintOptions();
  });
  popup.addEventListener('pointerdown', event => { const o = event.target.closest('[data-at]'); if (o) { event.preventDefault(); choose(options[+o.dataset.at]) } });

  document.addEventListener('submit', async event => {
    const f = event.target;
    if (!f.matches?.('[data-chat-invite]')) return;
    event.preventDefault();
    const id = here(), button = f.querySelector('button'), username = f.elements.username.value.trim();
    button.disabled = true;
    try {
      await API.post(`/v1/conversations/${id}/invitations`, { username });
      f.elements.username.value = ''; f.elements.username.blur();
      toast('已邀请 ' + username + '，对方在左栏能看到');
      await refreshPeople();
    } catch (error) { toast(say(error, { 404: '没有找到用户「' + username + '」', 409: '对方已经在群里，或邀请太多了', 422: '用户名至少 3 个字符' })) }
    finally { button.disabled = false }
  });
  document.addEventListener('change', async event => {
    const t = event.target;
    if (t.matches?.('[data-chat-add]') && t.value) { const bot = t.value; t.disabled = true; try { await setBots(ids => ids.includes(bot) ? ids : [...ids, bot]) } catch (error) { toast(say(error)); void refreshPeople() } }
    if (t.matches?.('[data-chat-open]')) {
      const id = here(); t.disabled = true;
      try { people.set(id, await API.patch(`/v1/conversations/${id}/members/me`, { bots_open: t.checked })) } catch (error) { toast(say(error)) }
      if (id === here()) paintPeople();
    }
  });

  /* A selected part of a file, waiting in the composer. */
  function quote(block, note) {
    const key = room(), list = files.get(key) || files.set(key, []).get(key);
    list.push({ name: tail(block.path), block }); if (note) input.value = note;
    S.asst = true; S.atab = 'chat'; renderAsst(); extras(); input.focus();
  }

  // Live updates ----------------------------------------------------------------------------
  const channel = id => 'conversation:' + id;
  const tell = (op, id) => { if (socket?.readyState === 1 && id) socket.send(JSON.stringify({ op, channels: [{ name: channel(id) }] })) };
  function connect() {
    if (stopped || socket || typeof WebSocket !== 'function') return;
    const url = new URL('/v1/ws', location.href);
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    let current;
    try { current = socket = new WebSocket(url) } catch { socket = null; return }
    current.onopen = () => { retry = 0; tell('subscribe', following); if (following) hint() };
    current.onclose = ({ code } = {}) => {
      socket = null;
      if ([4401, 4403, 1008].includes(code)) { stopped = true; return }
      clearTimeout(retryTimer); retryTimer = setTimeout(connect, Math.min(1000 * 2 ** retry++, 30000));
    };
    current.onmessage = event => {
      let frame; try { frame = JSON.parse(event.data) } catch { return }
      if (frame?.ch !== channel(following)) return;
      if (frame.op === 'resync') tell('subscribe', following);
      if (String(frame.type).startsWith('conversation.')) void refreshPeople();
      if (!frame.op || frame.op === 'resync') hint();
    };
  }
  const hint = () => { clearTimeout(hintTimer); hintTimer = setTimeout(() => { void loadMessages(S.ws, cidNow()); void asks?.loadDrafts() }, 150) };
  function follow() {
    const id = LIVE.on && S.asst ? here() || null : null;
    if (id === following) return;
    tell('unsubscribe', following); following = id;
    if (id) { connect(); tell('subscribe', id); if (isGroup(cidNow())) void fetchPeople(id).then(() => { if (id === here()) { count(); if (S.atab === 'people') paintPeople(); else renderAsst() } }, () => {}) }
  }

  // Unread marks, other people's changes and invitations.
  const seenKey = 'seen.' + LIVE.uid;
  let seen = load(seenKey, null);
  function mark(id, at) { if (id && at && (!seen[id] || seen[id] < at)) { seen[id] = at; save(seenKey, seen) } }
  function unread(chats) {
    const first = !seen; seen ??= {};
    const last = new Map(chats.map(c => [c.id, c.last_message_at]));
    if (first) for (const [id, at] of last) mark(id, at);
    if (S.asst && S.atab === 'chat' && document.visibilityState === 'visible') mark(here(), last.get(here()));
    let changed = false;
    for (const ws of Object.keys(WS)) for (const c of WS[ws].convs) {
      const id = convId(ws, c.id), is = !!id && !!last.get(id) && (seen[id] || '') < last.get(id);
      if (!!c.unread !== is) { c.unread = is; changed = true }
    }
    return changed;
  }
  let known = null;
  async function tick() {
    void asks?.loadDrafts();
    const [chats, waiting] = await Promise.all([API.get('/v1/conversations?limit=200').catch(() => null), API.get('/v1/conversation-invitations').catch(() => null)]);
    let changed = false;
    if (Array.isArray(waiting)) { const usable = waiting.filter(i => uuid.test(i.id)); changed = usable.length !== invites.length; invites = usable; LIVE.invites = usable.length }
    if (Array.isArray(chats)) {
      // Another tab, person or bot may have made, renamed or restaffed a chat.
      const own = new Set(Object.values(LIVE.group)), shape = list => list.map(c => [c.id, c.title, c.people, c.bot_ids].join()).sort().join('|');
      const now = shape(chats.filter(c => c.kind === 'group' && !c.archived_at || own.has(c.id)));
      if (known ? now !== known : shape(chats.filter(c => c.kind === 'group' && !c.archived_at)) !== shape(Object.values(LIVE.rooms))) await reloadWorkspaces();
      known = now;
      changed = unread(chats) || changed;
      for (const c of WS[S.ws].convs) {
        const latest = lastLine(chats.find(x => x.id === convId(S.ws, c.id))?.latest);
        if (latest && latest !== c.last) { c.last = latest; changed = true }
      }
    }
    if (changed) renderSide();
  }
  setInterval(() => { if (LIVE.on && document.visibilityState === 'visible') void tick() }, 20000);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { void tick(); void loadMessages(S.ws, cidNow()) } });

  const code = sessionStorage.getItem('mantle.join');
  if (code) { sessionStorage.removeItem('mantle.join'); join(code) }
  void tick();
  const quietly = run => (ws, cid) => run(convId(ws, cid)).catch(error => toast(say(error, { 404: '已经不在了，请刷新', 409: '内容刚刚变过，请再试一次' })));
  return { act, take, hold: () => mine?.hold(), needAsks, work: put, create: newRoom, invite, rename: quietly(rename), leave: quietly(leave), message, outgoing, quote, follow, extras, people: () => { paintPeople(); void refreshPeople(false) }, seen: () => { const list = S.msgs[S.ws]?.[cidNow()], last = list?.findLast(m => m.raw)?.raw; if (last && seen) mark(here(), last.created_at) } };
}
