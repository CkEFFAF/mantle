/* What waits for the owner in a chat: approvals and finished drafts, one at a time over the composer, and the
 * server's English notes in Chinese. Loaded by group-chat.js when a chat first has any of it. */
const STYLE = `
.cvtr{display:flex;flex-direction:column;gap:8px;line-height:1.65;font-size:13.5px}.cvtr p{margin:0}
.cvap{display:flex;align-items:center;gap:6px;width:100%;min-width:0;height:26px;padding:0 8px;border-radius:8px;font-size:12px;color:var(--muted);text-align:left}
.cvap svg{flex:none;color:var(--ok)}.cvap.no svg{color:var(--rose)}.cvap b{flex:none;font-weight:500}.cvap span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.cvap.wait b{color:var(--warn)}.cvap.wait:hover{background:var(--gray-soft)}
.cvth{display:flex;align-items:center;gap:4px;min-height:26px;margin-bottom:2px;font-size:12px}.cvth b{color:var(--accent-ink);margin-right:4px}.cvth span{color:var(--muted)}.cvth .iconbtn{width:26px;height:26px}.cvth .iconbtn:disabled{opacity:.3}.cvth .iconbtn+.iconbtn svg{transform:rotate(180deg)}.cvth .link{margin-left:auto}
#askTray pre{padding:6px 8px;border-radius:8px;background:var(--gray-soft);color:var(--fg);font:12px/1.5 ui-monospace,Menlo,Consolas,monospace;overflow:auto;max-height:68px;white-space:pre-wrap;overflow-wrap:anywhere}
#askTray{margin:0 12px 6px;padding:4px 10px 8px;border:1px solid var(--accent-line,var(--accent));border-radius:14px;background:var(--surface)}#askTray[hidden]{display:none}#askTray .cvq{padding:0;border:0;gap:6px}#askTray p,#askTray pre{margin:0}#askTray p{font-size:12.5px;line-height:1.5;overflow-wrap:anywhere}#askTray .cvq .btn{height:26px;font-size:12px}
.cvpm{position:relative;display:flex;flex-direction:column;align-items:center;text-align:center} .cvpm>i{display:grid;place-items:center;width:36px;height:36px;border-radius:11px;background:var(--accent-soft);color:var(--accent-ink)} .cvpm>b{margin-top:8px;font-size:14px;line-height:1.45;overflow-wrap:anywhere} .cvpm>p{margin:6px 0 0;font-size:12.5px;line-height:1.55;color:var(--muted)} .cvpm>pre{box-sizing:border-box;width:100%;margin:8px 0 0;padding:8px 10px;max-height:110px;overflow:auto;border-radius:8px;background:var(--gray-soft);font:12px/1.55 ui-monospace,Menlo,Consolas,monospace;text-align:left;white-space:pre-wrap;overflow-wrap:anywhere} .cvpm>small{margin-top:6px;font-size:12px} .cvpm>div{display:flex;flex-direction:column;gap:6px;width:100%;margin-top:12px} .cvpm>div .btn,#askTray .cvpm>div .btn{justify-content:center;width:100%;height:auto;min-height:36px;font-size:13px}
.cvdr{display:flex;gap:8px;align-items:flex-start;width:100%;min-width:0;padding:8px 10px;border-radius:10px;background:var(--gray-soft);text-align:left}.cvdr:hover{background:var(--accent-soft)}.cvdr svg{flex:none;margin-top:2px;color:var(--accent)}.cvdr span{min-width:0;display:grid;gap:2px}.cvdr b{font-weight:600;font-size:13px;overflow-wrap:anywhere}.cvdr small{color:var(--muted);font-size:12px;line-height:1.5;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.cvqa{display:flex;flex-direction:column;align-items:flex-start;gap:6px}.cvok{display:flex;align-items:baseline;gap:6px;margin:0;color:var(--ok);font-size:12.5px}.cvok span{overflow-wrap:anywhere}.cvok svg{flex:none;transform:translateY(2px)}
#askTray .cvqp{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden;white-space:pre-line}#askTray .cvop{flex-direction:column;flex-wrap:nowrap;align-items:stretch;gap:4px;max-height:min(260px,36vh);overflow:auto}#askTray .cvop .btn{flex:none;height:auto;min-height:28px;padding:5px 10px;justify-content:flex-start;line-height:1.45;overflow-wrap:anywhere}#askTray .cvop .link{align-self:flex-start;margin:2px 0 0;padding:4px 0}
`;
export function mountAsks(host) {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(STYLE);
  document.adoptedStyleSheets.push(sheet);
  const { LIVE, S, WS, BOT, API, esc, ic, form, uuid, cidNow, loadMessages, openDraft, toast, vModal, stepped, rich } = host;
  // The server words these for the bot, in English. People read them here in Chinese, old messages included.
  const NOTE = { 'Is this about one of my tasks, or something new?': '这条消息是接着哪个任务说，还是一件新的事？', 'Start a new task': '开始新任务', Approve: '批准', Deny: '拒绝', "Research project is outside the bot's access": '这个 Bot 还不是当前科研项目的成员，不能在这里工作。请在「科研 · 工作面 Bot」里把它加为成员。', 'Always allow': '以后都允许',
    'Allow once': '只允许这次', 'Turn on': '允许', 'Not allowed. The bot goes on without it.': '没有允许。Bot 会先做不需要它的部分。', 'Always allow in this folder': '这个文件夹以后都允许', 'May I go ahead?': '可以继续吗？', Waiting: '正在等待',
    'Approved once. Call the tool again to go ahead.': '已允许这一次。', 'Approved for this folder. Call the tool again to go ahead.': '已允许，这个文件夹以后不再询问。',
    'Denied. Do not try this again; find another way or ask the user.': '已拒绝，这一步没有执行。Bot 会换个办法，或者来问你。', 'Approved once. Resuming the requested operation.': '已允许这一次，继续执行。',
    'Approved. A rule for this action was saved.': '已允许，并记住了这类操作。', 'Approved once. The agent continues.': '已允许这一次，Agent 继续。', 'Denied. The agent was told no.': '已拒绝，并告诉了 Agent。',
    'Approval expired or cancelled: the user said something first. The action was not done. Follow their message, and ask again only if it is still needed.': '你先说了别的，这一步没有执行。需要时会重新请求。',
    'Approval expired or cancelled. The action was not authorized.': '请求已过期或取消，这一步没有执行。', 'The local agent is not installed': '设备上没有装这个 Agent', 'The local agent is unavailable': '本地 Agent 现在不可用',
    'The local agent inventory is unavailable': '暂时读不到设备上的 Agent 列表', "This bot's agent settings are incomplete": '这个 Bot 的执行方式没有设置完整', "The bot's device is no longer enrolled": '这个 Bot 的设备已经移除',
    'Agent device is outside the bot placement': '这台设备不在 Bot 允许使用的范围内', 'Agent launch denied by bot policy': 'Bot 的权限设置不允许启动 Agent', 'Agent request denied by policy': 'Bot 的权限设置不允许这一步',
    'The agent folder is no longer authorized': '工作文件夹的授权已失效', 'The executor changed. Start a new task.': '执行方式变了，请重新发一次', 'Refresh agent inventory and check the policy settings': '请刷新设备上的 Agent 列表，并检查权限设置',
    'Could not resume the approved agent operation': '没能接着做已批准的操作，请重新发一次', 'The approved operation is no longer available.': '已批准的操作已失效，请重新发一次', 'No model could answer': '没有可用的模型，请检查模型设置', 'The model service is not answering': '模型服务暂时没有响应，自动重试了几次仍不行。之前的步骤都在，稍后回复「继续」接着做',
    'A usage limit was reached': '用量到上限了', 'The model stream ended early': '模型的回复中断了，请再试一次', 'The run reached its turn limit': '做了很多步还没做完，先停下了。回复「继续」接着做' };
  const agentOf = id => ({ claude: 'Claude Code', codex: 'Codex', gemini: 'Gemini CLI', opencode: 'OpenCode' })[id.split('-')[0]] || id;
  // "tool · scope · key=value · 5110 chars · fingerprint": what it does, where and how much. The content is not in it.
  const DOES = { 'research.doc.draft': '往研究库提交一份文档草稿', 'records.put': '写一条记录', 'memory.remember': '记住一条内容', 'files.share': '分享文件', 'device.copy': '在设备之间复制文件', 'device.note': '写设备档案',
    'bots.create': '新建 Bot', 'bots.update': '修改 Bot', 'chats.create': '新建群聊', 'chats.update': '修改群聊', 'tasks.update': '更新任务' };
  function toolAsk(text) {
    const [tool, ...parts] = text.split(' · '), notes = [];
    for (const part of parts) {
      const where = /^user:[0-9a-f-]{36}(?:\/domain:([^/]+))?/.exec(part), size = /^(\d+) chars$/.exec(part);
      if (where) { if (where[1]) notes.push((WS[where[1]]?.name || where[1]) + '工作面') }
      else if (size) notes.push(`约 ${size[1]} 字符`);
      else if (!/^[0-9a-f]{12}$/.test(part)) notes.push(part.replace(/^name=/, '名称 ').replace(/^kind=/, '类型 ').replace(/^type=/, '类型 '));
    }
    return `想${DOES[tool] || '使用工具 ' + tool}${notes.length ? `（${notes.join('，')}）` : ''}`;
  }
  const SAID = [
    [/^May (.+?) run( as administrator)?( in the background)? `([\s\S]*)` in (.+) on (.+)\?$/, (_, who, root, back, code, at, on) => ({ text: `${who} 想${root ? '以管理员（root）身份' : ''}在「${on}」的 ${at} ${back ? '后台' : ''}执行命令：`, code, ...(root ? { perm: 'admin', who, on } : {}) })],
    [/^May (.+?) use the experiment SDK on (.+)\?$/, (_, who, on) => ({ text: `${who} 想在「${on}」使用实验 SDK`, perm: 'sdk', who, on })],
    [/^May (.+?) run the (\S+) agent in (.+) on (.+?)( \(.*\))?\?$/, (_, who, agent, at, on, only) => ({ text: `${who} 想在「${on}」启动 ${agentOf(agent)}，工作文件夹 ${at}${only ? '。只限这次任务，只能读取和回复，不能联网' : ''}` })],
    [/^May (.+?) (write|read) (.+) on (.+)\?$/, (_, who, op, path, on) => ({ text: `${who} 想${op === 'write' ? '写入' : '读取'}「${on}」上的 ${path}` })],
    [/^The (\S+) agent on (.+?) asks to: ([\s\S]*)$/, (_, agent, on, what) => ({ text: `「${on}」上的 ${agentOf(agent)} 请求：`, code: what.replace(/^Kind: /gm, '类型：').replace(/^Path: /gm, '文件：') })],
    [/^Run (\S+) in (.+) on (.+)$/, (_, agent, at, on) => ({ text: `在「${on}」启动 ${agentOf(agent)}，工作文件夹 ${at}` })],
    [/^([a-z_]+(?:\.[a-z_]+)+ · [\s\S]*)$/, (_, all) => ({ text: toolAsk(all) })],
    [/^(\S+) kept failing$/, (_, tool) => ({ text: `${tool} 连续失败，先停下了。回复「继续」可以再试` })],
    [/^A tool kept failing$/, () => ({ text: '有个工具连续失败，先停下了。回复「继续」可以再试' })],
    [/^(.+) is offline$/, (_, on) => ({ text: `「${on}」离线，上线后会接着做` })],
  ];
  function said(raw) {
    const [text, from] = String(raw || '').split(/\nUntrusted sources: (?=[^\n]*$)/), found = SAID.find(([shape]) => shape.test(text));
    const out = NOTE[text] ? { text: NOTE[text] } : found ? found[1](...text.match(found[0])) : { text };
    if (from) {
      const tags = from.split(', '), on = tags.filter(t => t.startsWith('device:')).map(t => LIVE.hosts?.[t.slice(7)] ? `设备「${LIVE.hosts[t.slice(7)]}」` : '一台设备'), rest = tags.length - on.length;
      out.from = '起因里有未经核实的内容，来自' + [...on, ...(rest ? [`${rest} 条对话或任务内容`] : [])].join('、');
    }
    return out;
  }
  const zh = text => said(text).text;
  LIVE.said = said;
  LIVE.plain = text => { const { text: line, code } = said(text); return line + (code ? ' ' + code : '') };
  // An approval takes one line in the chat. The one to decide is in the tray over the composer.
  const approval = b => b.type === 'choice' && ['once', 'deny'].every(id => b.options?.some(o => o.id === id));
  const asking = m => m?.raw && m.raw.status !== 'redacted' && m.raw.content?.find(approval);
  // What a bot asks in its own words (ask_user): the chat shows it whole, the tray has the answers to tap.
  const closed = new Set();
  const asksChoice = m => m?.raw && m.raw.status !== 'redacted' && m.raw.content?.[0]?.type === 'choice' && m.raw.content[0].question_id === 'question' ? m.raw.content[0] : null;
  const shown = () => { const rows = new Map(); for (const m of S.msgs[S.ws]?.[cidNow()] || []) for (const x of m.marks ? m.marks.flatMap(k => (k.tasks || []).flatMap(t => t.log)) : [m]) if (x?.raw) rows.set(x.id, x); return [...rows.values()] };
  // The same question in words only: without options, or from before the buttons. It is the last thing said by a task that waits for the owner.
  function asksWords(m) {
    const r = m?.raw;
    if (!r?.task_id || r.author_kind !== 'bot' || r.status !== 'complete' || r.content?.some(b => b.type === 'choice') || !S.tasks.some(t => t.ask && t.id === r.task_id)) return null;
    if (shown().some(x => x.raw.task_id === r.task_id && x.raw.author_kind === 'bot' && x.raw.created_at > r.created_at)) return null;
    const text = (r.content || []).map(b => b.text || '').join('\n').trim(), list = r.content[0]?.type === 'notice' && /\n- [^\n]+(?:\n- [^\n]+)*$/.exec(text);
    const prompt = list && list.index ? text.slice(0, list.index) : text;
    return prompt ? { prompt: prompt.length > 300 ? prompt.slice(0, 300) + '…' : prompt, words: true, options: list && list.index ? list[0].trim().split('\n').map(o => ({ id: o.slice(2), label: o.slice(2) })) : [] } : null;
  }
  const asksYou = m => asksChoice(m) || asksWords(m);
  // Answered in words, or followed by a newer question of the same task: nothing to tap any more.
  // A question whose task has ended (skipped, stopped, cancelled) asks no longer; one newer than the last look at the tasks still may.
  const open = r => !r.task_id || !(Date.parse(r.created_at) < LIVE.tasksAt) || S.tasks.some(t => t.ask && t.id === r.task_id);
  const unanswered = (m, rows = shown()) => { const b = asksYou(m); return !!b && !b.answered && open(m.raw) && !m.raw.author_name && !closed.has(m.id) && !rows.some(x => x.raw.reply_to === m.id && x.raw.author_kind === 'user' || x.raw.task_id === m.raw.task_id && x.raw.created_at > m.raw.created_at && (x.raw.author_kind === 'user' || asksYou(x))) };
  const questions = () => { const rows = shown(); return rows.filter(m => unanswered(m, rows)) };
  function questionCard(m) {
    const b = asksYou(m), picked = b?.options.find(o => o.id === b.answered);
    if (!b) return '';
    return `<div class="cvqa">${rich(b.prompt, [])}${picked ? `<p class="cvok">${ic('check', 13)}<span>${esc(picked.label)}</span></p>` : unanswered(m) ? `<button type="button" class="link small" data-chat="toask" data-id="${m.id}">等你回答</button>` : ''}</div>`;
  }
  const questionTray = m => `<div class="cvq"><p class="cvqp">${esc(asksYou(m).prompt)}</p><div class="cvop">${asksYou(m).options.map(o => `<button type="button" class="btn sm2" data-chat="${asksYou(m).words ? 'tell' : 'choose'}" data-id="${m.id}" data-option="${esc(o.id)}">${esc(o.label)}</button>`).join('')}<button type="button" class="link small" data-chat="reply" data-id="${m.id}">自己写…</button><button type="button" class="link small" data-chat="skip" data-id="${m.id}" data-task="${m.raw.task_id || ''}" title="不回答，这件事到此为止，不会叫醒 Bot">跳过</button></div></div>`;
  const waiting = () => (S.msgs[S.ws]?.[cidNow()] || []).flatMap(m => m.marks ? m.marks.flatMap(k => k.asks || []) : [m]).filter(m => { const b = asking(m); return b && !b.answered });
  const whoAsks = m => BOT[LIVE.keyOf[m.raw.author_id]]?.n || m.name || 'Bot';
  // Used while the lines of chat-activity.js are not there; those open the details in a window.
  function approvalLine(m, b) {
    const brief = LIVE.plain(b.prompt).replace(/\s+/g, ' '), name = whoAsks(m), line = esc(brief.startsWith(name) ? brief : name + ' ' + brief);
    if (!b.answered) return `<button type="button" class="cvap wait" data-m="${m.id}" data-chat="toask" data-id="${m.id}">${ic('bell', 13)}<b>等你批准</b><span>${line}</span></button>`;
    const no = b.answered === 'deny';
    return `<div class="cvap${no ? ' no' : ''}" data-m="${m.id}">${ic(no ? 'x' : 'check', 13)}<b>${no ? '未允许' : '已允许'}</b><span>${line}</span></div>`;
  }
  // Like a phone: what is asked for, what it means, and the answers one under another.
  LIVE.permCard = (prompt, attrs, options = ['once', ...(/run as administrator/.test(prompt) ? ['always'] : []), 'deny']) => {
    const { perm, who, on, code, from } = said(prompt), admin = perm === 'admin';
    const words = { once: admin ? '只允许这次' : '允许', always: '以后都允许', deny: '不允许' };
    return `<div class="cvq cvpm"><i>${ic(admin ? 'key' : 'flask', 18)}</i><b>允许「${esc(who)}」${admin ? `在「${esc(on)}」使用管理员权限？` : `在「${esc(on)}」使用实验 SDK？`}</b>
      <p>${admin ? '它能以 root 身份改动系统文件、重启服务。这次要执行：' : '开启后，这台设备上的 Bot 能读写你的实验记录、提交 GPU 队列。不包括文件和其他数据，随时可以在设备页关掉。'}</p>${code ? `<pre>${esc(code)}</pre>` : ''}${from ? `<small class="muted">${esc(from)}</small>` : ''}
      <div>${options.map(o => `<button type="button" class="btn ${o === 'once' ? 'primary' : ''}" ${attrs} data-option="${o}">${words[o]}</button>`).join('')}</div></div>`;
  };
  LIVE.permTrouble = error => error.status === 409 ? error.details?.reason === 'offline' ? '设备不在线，连上后再允许' : error.details?.reason === 'old' ? '请先更新这台设备的 Mantle 客户端' : '这个请求已经处理过了' : error.status === 503 ? '设备没有回应，请再试一次' : error.status === 404 ? '这个请求已经失效' : '没有成功，请重试';
  const mine = id => LIVE.bots.find(b => b.id === id);
  LIVE.askButtons = m => `<div>${asking(m).options.map(o => `<button type="button" class="btn sm2 ${o.id === 'once' ? 'primary' : ''}" data-chat="choose" data-id="${m.id}" data-option="${esc(o.id)}">${esc(zh(o.label))}</button>`).join('')}${
    mine(m.raw.author_id) ? `<button type="button" class="link small" data-chat="trust" data-bot="${m.raw.author_id}">操作放权…</button>` : ''}</div>`;
  // Full trust: the bot stops asking, also in what it is doing now. Turning it on needs a fresh sign-in.
  function trust(id) {
    const bot = mine(id), on = bot?.permission_mode?.preset !== 'full_trust';
    if (!bot) return;
    const save = async () => {
      try { Object.assign(bot, await stepped(() => API.req('PUT', `/v1/bots/${id}/full-trust`, { on }))) }
      catch (error) { throw Error(error.code === 'cancelled' ? '没有确认身份，设置没有改变' : '没有改成，请重试') }
      let left = 0;
      if (on) for (const m of waiting().filter(x => x.raw.author_id === id)) await stepped(() => API.post('/v1/messages/' + m.id + '/choose', { option_id: 'once' })).catch(() => { left++ });
      toast(on ? left ? `已给 ${bot.name} 操作放权；有 ${left} 个旧请求没有批准成功，请再看一下` : `已给 ${bot.name} 操作放权` : `${bot.name} 恢复为有风险的先问你`);
      LIVE.chat?.people(); void loadMessages(S.ws, cidNow());
    };
    vModal(on ? `给 ${bot.name} 操作放权？` : `收回 ${bot.name} 的操作放权？`, on
      ? `<div class="cvtr"><p>之后它写文件、运行命令、启动 Agent、对外发送、花钱、删除都不再问你。正在做的任务马上按这个来，等你批准的请求也一并允许。</p>
        <p><b>风险：</b>它读到的网页或文件里如果藏着恶意指令，不会再有人把关。你开放了「允许别人 @」时，别人交给它的事也不再问你。</p>
        <p><b>不包括内容审核：</b>文档草稿、科研提案、图解、题目和测试集评估照旧等你审。</p>
        <p class="muted">你单独设为「先问我」或「禁止」的动作、它能用的设备、设备自己限定的文件夹仍然有效。随时可以在群成员里收回。</p></div>`
      : '<p>之后写文件、运行命令、对外发送、花钱、删除会先问你。</p>', on ? '操作放权' : '收回', save, 'chat-trust');
  }
  // Drafts of the project this chat is about wait here too, with their names; the text opens in a window.
  let asked = null, drafts = { scope: '', rows: [] }, drafting = 0;
  const proposals = new Map();
  const draftScope = () => { const scope = cidNow() === 'g' ? LIVE.spaces?.[S.ws]?.hub_id : LIVE.rooms[cidNow()]?.scope_id; return LIVE.on && scope?.includes('/domain:research/project:') ? scope : '' };
  async function loadDrafts() {
    const scope = draftScope(), turn = ++drafting;
    if (!scope) { drafts = { scope, rows: [] }; return }
    if (drafts.scope !== scope) drafts = { scope, rows: [] };
    const query = '?scope=' + encodeURIComponent(scope);
    try {
      const rows = (await API.get('/v1/research/candidates' + query + '&status=pending')).filter(c => c.tool === 'research.doc.draft' && c.status === 'pending' && uuid.test(c.id)).reverse();
      const full = await Promise.all(rows.map(async c => { if (!proposals.has(c.id)) proposals.set(c.id, (await API.get('/v1/research/candidates/' + c.id + query)).proposal); const same = await API.get('/v1/research/candidates/' + c.id + '/target' + query).catch(() => null); return { ...c, ...proposals.get(c.id), code: same?.code } }));
      if (turn !== drafting || scope !== draftScope()) return;
      drafts = { scope, rows: full }; tray();
    } catch { /* The library lists them too, and the next look tries again. */ }
  }
  LIVE.draftsChanged = () => { void loadDrafts(); void loadMessages(S.ws, cidNow()) };
  function tray() {
    let box = document.getElementById('askTray');
    if (!box) { box = Object.assign(document.createElement('div'), { id: 'askTray' }); box.setAttribute('role', 'region'); box.setAttribute('aria-label', '等你处理'); form.before(box) }
    if (drafts.scope !== draftScope()) void loadDrafts();
    const list = S.asst && S.atab === 'chat' ? [...[...waiting(), ...questions()].map(m => ({ id: m.id, m })), ...(drafts.scope === draftScope() ? drafts.rows : []).map(c => ({ id: 'draft:' + c.id, c }))] : [];
    const at = Math.max(0, list.findIndex(x => x.id === asked)), one = list[at], { m, c } = one || {}, q = m && asksYou(m);
    box.hidden = !one; asked = one?.id || null;
    const step = (to, label, icon) => `<button type="button" class="iconbtn sm" data-chat="toask" data-id="${list[to]?.id || ''}" aria-label="${label}" ${list[to] ? '' : 'disabled'}>${ic(icon, 14)}</button>`;
    const head = !one ? '' : `<div class="cvth"><b>${c ? '等你审阅' : q ? esc(whoAsks(m)) + ' 问你' : '等你批准'}</b>${list.length > 1 ? `<span>${at + 1} / ${list.length}</span>${step(at - 1, '上一项', 'chevL')}${step(at + 1, '下一项', 'chevL')}` : ''}${m ? `<button type="button" class="link small" data-chat="${q ? 'look' : 'show'}" data-id="${m.id}">${q ? '看原文' : '详情'}</button>` : ''}</div>`;
    const draft = (what, label, extra = '') => `<button type="button" class="btn sm2 ${extra}" data-chat="draft" data-id="${c.id}" data-what="${what}">${label}</button>`;
    const b = m && asking(m), perm = b && said(b.prompt).perm, html = !one ? '' : head + (q ? questionTray(m) : perm ? LIVE.permCard(b.prompt, `data-chat="choose" data-id="${m.id}"`, b.options.map(o => o.id)) : m
      ? `<div class="cvq">${question(b.prompt, whoAsks(m))}${LIVE.askButtons(m)}</div>`
      : `<div class="cvq"><p>${esc(BOT[LIVE.keyOf[c.bot_id]]?.n || 'Bot')} 写好了一份${c.kind === 'manual' ? '实验手册' : '领域文档'}草稿</p><button type="button" class="cvdr" data-chat="draft" data-id="${c.id}" data-what="open">${ic('file', 15)}<span><b>${esc(c.name || '文档草稿')}</b><small>${esc(c.summary || '')}</small></span></button><div>${draft('open', '看全文', 'primary')}${draft('back', '退回修改')}${draft('keep', c.code ? `更新 ${esc(c.code)}…` : '存进研究库')}</div></div>`);
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html }
  }
  const question = (text, who = '') => { const { text: line, code, from } = said(text); return `<p>${esc(line.startsWith('想') ? (who + ' ' + line).trim() : line)}</p>${code ? `<pre>${esc(code)}</pre>` : ''}${from ? `<small class="muted">${esc(from)}</small>` : ''}` };
  LIVE.askHtml = question;
  async function act(button) {
    if (button.dataset.chat === 'trust') return trust(button.dataset.bot);
    // Not worth an answer: the task that asked ends here, and nobody is woken.
    if (button.dataset.chat === 'skip') {
      const { task, id } = button.dataset;
      button.disabled = true;
      try { if (task) await API.post('/v1/tasks/' + task + '/cancel') }
      catch (error) { if (error.status !== 409) { button.disabled = false; return toast('没有跳过，请重试') } }
      S.tasks = S.tasks.filter(t => t.id !== task); closed.add(id); tray();
      return toast('已跳过');
    }
    if (button.dataset.chat === 'look') {
      const at = document.querySelector(`#abody [data-m="${CSS.escape(button.dataset.id)}"]`);
      return at ? at.scrollIntoView({ block: 'center', behavior: 'smooth' }) : LIVE.acts?.open(shown().find(m => m.id === button.dataset.id)?.raw.task_id);
    }
    if (button.dataset.chat === 'toask') {
      asked = button.dataset.id; tray();
      const box = document.getElementById('askTray');
      return (box.querySelector('.cvth [data-chat=toask]:not(:disabled)') || box.querySelector('[data-option],[data-what]'))?.focus();
    }
    button.disabled = true;
    try { await openDraft(drafts.scope, button.dataset.id, button.dataset.what) } catch { toast('草稿没有打开，请重试') } finally { button.disabled = false }
  }
  return { zh, question, asking, line: approvalLine, card: questionCard, close: id => { closed.add(id); tray() }, tray, loadDrafts, act };
}
