/* The review council (0018): several Bots read one piece of content from viewpoints proposed for it,
 * the owner ticks what is right, and that goes back to the author. Opened beside the content. */
const css = `
.kbwin.rv{display:grid;grid-template:44px minmax(0,1fr)/minmax(0,1fr) minmax(340px,41%);width:min(1280px,calc(100vw - 24px));height:min(860px,calc(100vh - 24px))}
.kbwin.rv>header{grid-column:1/-1}
.rv0{display:flex;flex-direction:column;min-height:0;border-left:1px solid var(--line2);background:var(--panel);font-size:13.5px}
.rvb{flex:1;min-height:0;overflow:auto;padding:14px 16px;display:flex;flex-direction:column;gap:12px;overflow-wrap:anywhere}
.rvb>*{flex:none}
.rvf{flex:none;display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 16px;border-top:1px solid var(--line2);background:var(--surface)}
.rvf span{flex:1;min-width:140px;font-size:12.5px;line-height:1.5;color:var(--muted)}
.rvh{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;margin:0}.rvh h3{margin:0;font-size:14.5px;flex:1}.rvh .link{font-size:12.5px}
.rvwait{display:flex;align-items:center;gap:10px;padding:14px;border:1px solid var(--line);border-radius:12px;background:var(--surface);line-height:1.6}
.rvwait time,.rvs time{color:var(--accent-ink);font-variant-numeric:tabular-nums}
.rvspin{flex:none;width:14px;height:14px;box-sizing:border-box;border:2.5px solid color-mix(in srgb,var(--accent) 25%,transparent);border-top-color:var(--accent);border-radius:50%;animation:rvspin .8s linear infinite}@keyframes rvspin{to{transform:rotate(1turn)}}
@media (prefers-reduced-motion:reduce){.rvspin{animation:rvdim 2s ease-in-out infinite}@keyframes rvdim{50%{opacity:.35}}}
.rvseat{display:grid;gap:6px;padding:10px 12px;border:1px solid var(--line);border-radius:12px;background:var(--surface)}
.rvseat .link{flex:none}.rvseat>div{display:flex;align-items:center;gap:8px;min-width:0}.rvseat .why{margin:0;font-size:12.5px;line-height:1.55;color:var(--muted)}
.rvseat input,.rvseat textarea,.rvseat select,.rvnote{box-sizing:border-box;width:100%;min-width:0;border:1px solid transparent;border-radius:8px;padding:5px 7px;background:transparent;color:inherit;font:inherit;line-height:1.55;resize:none}
.rvseat input{font-weight:600;font-size:14px}.rvseat textarea{field-sizing:content;min-height:32px}.rvseat select,.rvnote{border-color:var(--line);background:var(--surface)}
.rvseat :is(input,textarea):hover,.rvseat :is(input,textarea):focus{border-color:var(--line)}
.rvwho{display:flex;flex-wrap:wrap;gap:6px}.rvwho button{display:inline-flex;align-items:center;gap:6px;max-width:100%;padding:4px 10px 4px 5px;border:1px solid var(--line);border-radius:16px;background:var(--surface);color:inherit;font-size:13px;line-height:1.4;text-align:left}.rvwho small{color:var(--muted)}.rvwho [aria-pressed=true]{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 12%,var(--surface))}
.rvkept{display:flex;flex-wrap:wrap;gap:6px}.rvkept>span{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:14px;background:var(--surface);font-size:12.5px}
.rvkept button{height:26px;padding:0 4px 0 10px;color:inherit}.rvkept button+button{padding:0 8px 0 2px;color:var(--muted)}
.rvs{display:grid;gap:2px;padding:6px 12px;border:1px solid var(--line);border-radius:12px;background:var(--surface)}
.rvs>div{display:flex;align-items:center;gap:8px;min-height:30px;min-width:0}.rvs b{font-weight:600;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.rvs small{flex:none;font-size:12.5px;color:var(--muted)}.rvs small.bad{color:var(--rose)}
.rvg{display:grid;gap:8px}.rvg.many{padding:8px;border:1px dashed var(--line);border-radius:14px}.rvg>em{font-style:normal;font-size:12px;color:var(--accent-ink)}
.rvo{display:grid;grid-template-columns:auto minmax(0,1fr);gap:6px 10px;padding:10px 12px;border:1px solid var(--line);border-radius:12px;background:var(--surface);cursor:pointer}
.rvo.on{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}.rvo>input{width:18px;height:18px;margin:2px 0 0;accent-color:var(--accent)}
.rvo p{margin:0;line-height:1.65}.rvo .fix{color:var(--fg)}.rvo .fix::before{content:'改法 ';color:var(--muted);font-size:12px}
.rvo>div{display:grid;gap:6px;min-width:0}.rvo .by{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:12px;color:var(--muted)}.rvo .by .link{margin-left:auto;font-size:12px}
.rvo blockquote{margin:0;padding-left:8px;border-left:2px solid var(--line);font-size:12.5px;line-height:1.5;color:var(--muted);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.rvd{display:grid;gap:4px;font-size:13px;line-height:1.6}.rvd>div{display:grid;grid-template-columns:18px minmax(0,1fr);white-space:pre-wrap}.rvd>div::before{content:'−';color:var(--rose)}.rvd>div:last-child::before{content:'+';color:var(--teal)}.rvd .was{color:var(--muted)}.rvd .gone{color:var(--muted);font-style:italic}
.rvo.plain{grid-template-columns:minmax(0,1fr)}.rvo.plain .want{color:var(--muted);font-size:12.5px}
.rvl.ok{background:var(--teal-soft);color:var(--teal)}.rvl{padding:0 6px;border-radius:6px;line-height:19px;background:var(--gray-soft)}.rvl.l3{background:var(--rose-soft);color:var(--rose)}.rvl.l2{background:var(--amber-soft);color:var(--amber)}
.rv0 .cmta{margin:0;box-sizing:border-box}.rvtell{margin:0;padding:10px 12px;border-radius:10px;background:var(--gray-soft);line-height:1.6}.rvtell.bad{background:var(--rose-soft);color:var(--rose)}
::highlight(rv-all){background-color:rgb(250 204 21/.24)}
::highlight(rv-on){background-color:rgb(250 204 21/.6)}
@media (max-width:760px){.kbwin.rv{grid-template:44px minmax(0,2fr) minmax(0,3fr)/minmax(0,1fr);width:100%;height:100%}.rv0{border-left:0;border-top:1px solid var(--line);box-shadow:0 -8px 24px var(--shadow)}.rvb{padding:12px 14px}.rvf{padding:8px 14px}.rvf .btn{flex:1}.rvf span{flex-basis:100%}.rvseat :is(input,textarea,select),.rvnote,.rv0 .cmta{font-size:16px}}
`;
const LEVEL = { 3: '必须改', 2: '建议改', 1: '可改可不改' };
// Only the words are compared: whether it is right is for the owner, or another look, to say.
const BECAME = { changed: ['ok', '原句改了'], removed: ['ok', '原句删了'], near: ['l2', '原句还在，旁边改了'], same: ['l3', '这里没动'], own: ['', '没有对应的原句'] };
const ACTIVE = new Set(['queued', 'running', 'waiting']);
const skip = /[\s*_`#>|~]/;
// Bare text and where each character came from, so a quote is found across bold marks and lines.
const bare = text => { let out = ''; const at = []; for (let i = 0; i < text.length; i++) if (!skip.test(text[i])) { out += text[i]; at.push(i) } return [out, at] };

export function mountCouncil({ LIVE, API, av, esc, ic, uiState, toast }) {
  document.head.append(Object.assign(document.createElement('style'), { textContent: css }));
  const kept = new Map();   // What was ticked and written, by council, while the page is open.
  const bot = id => LIVE.bots?.find(b => b.id === id), name = id => bot(id)?.name || 'Bot';
  const face = id => LIVE.keyOf[id] ? av(LIVE.keyOf[id], 1).replace(/ data-studio-bot="[^"]*"/, '') : `<span class="av gray sm">${LIVE.face()}</span>`;
  const agent = r => ({ claude: 'Claude Code', codex: 'Codex', gemini: 'Gemini CLI', opencode: 'OpenCode' })[r.agent?.split('-')[0]] || r.agent;
  const runs = b => b.runtime?.kind === 'acp' ? agent(b.runtime) : b.model_profiles?.chat?.[0]?.model || '内置模型';
  const spent = (from, to = Date.now()) => { const s = Math.max(0, Math.round((to - new Date(from)) / 1000)); return s < 60 ? s + ' 秒' : Math.floor(s / 60) + ' 分 ' + String(s % 60).padStart(2, '0') + ' 秒' };
  const clock = from => `<time data-rv-from="${esc(from)}">${spent(from)}</time>`;

  /* `box` is the window, `text()` the element that shows the content; `sent()` runs once it went back. */
  function open({ box, text, kind, scope, id, version, author, then = '改好后通知你来看', sent, go }) {
    const el = Object.assign(document.createElement('aside'), { className: 'rv0' });
    el.setAttribute('aria-label', '审议院');
    el.innerHTML = '<div class="rvb"></div><footer class="rvf" hidden></footer>';
    const main = el.querySelector('.rvb'), foot = el.querySelector('.rvf');
    let c = null, redo = null, compare = false, lenses = [], draft = null, on = null, busy = '', error = '', failed = false, timer = 0, shut = false, typing = false;
    box.classList.add('rv'); box.append(el);
    const mine = () => { if (!kept.has(c.id)) kept.set(c.id, { ticks: new Set(), words: new Map(), edit: new Set(), own: [] }); return kept.get(c.id) };
    const able = () => (LIVE.bots || []).filter(b => b.status === 'active' && (kind !== 'research_draft' || b.projects?.includes(scope)));
    const to = () => c?.writer || author, stale = () => !c.current && c.subject_version !== version;
    const opinions = () => c.seats.flatMap(s => s.opinions.map(o => ({ ...o, key: s.id + ':' + o.index, seat: s })));
    const reading = () => c?.status === 'planning' || c?.status === 'reviewing';

    /* ---------- choosing who looks at what ---------- */
    // `only`: the Bots picked by hand, none means whoever suits. `own`: written or changed by hand. `set`: its Bot was.
    const blank = (seats = []) => ({ note: c.note, seats, only: new Set() });
    const many = id => draft.seats.filter(s => s.bot_id === id).length;
    const least = ids => ids.reduce((a, b) => many(b) < many(a) ? b : a, ids[0]);
    const fresh = () => {
      const all = able().map(b => b.id), others = all.filter(b => b !== author), from = draft?.only.size ? all.filter(b => draft.only.has(b)) : others.length ? others : all;
      return { lens: '', looks_at: '', why: '', own: true, bot_id: (draft ? least(from) : from[0]) || '' };
    };
    // Only the picked Bots read, about equally many viewpoints each; what was set by hand stays.
    function spread() {
      const ids = [...draft.only], room = Math.ceil(draft.seats.length / ids.length), kept = new Map(), left = [];
      if (!ids.length) return;
      for (const s of [...draft.seats].sort((a, b) => !!b.set - !!a.set)) {
        const n = kept.get(s.bot_id) || 0;
        if (draft.only.has(s.bot_id) && (s.set || n < room)) kept.set(s.bot_id, n + 1); else left.push(s);
      }
      for (const s of left) { s.bot_id = ids.reduce((a, b) => (kept.get(b) || 0) < (kept.get(a) || 0) ? b : a); s.set = false; kept.set(s.bot_id, (kept.get(s.bot_id) || 0) + 1) }
    }
    const back = () => redo && c.id !== redo.council_id ? '<div class="rvh"><button class="link" data-rv="compare">看上次的意见改了没有</button></div>' : '';
    function choose() {
      const bots = able(), wait = c.status === 'planning', left = lenses.filter(l => !draft.seats.some(s => s.lens === l.lens));
      main.innerHTML = `${back()}<div class="rvh"><h3>${c.changes_only ? '只审改动' : '请谁来看，看什么'}</h3>${c.status === 'ready' ? '<button class="link" data-rv="replan">重新提视角</button>' : ''}</div>
        ${wait ? `<div class="rvwait" role="status"><i class="rvspin"></i><div>正在读这份内容，想该从哪些角度看 ${clock(c.updated_at)}<br><small class="muted">想好会自动加到下面。可以先选 Bot、写重点，也可以自己加视角直接开始。</small></div></div>` : ''}
        ${bots.length ? `<div class="small muted">请哪些 Bot 来看（不选就自动搭配）</div><div class="rvwho" role="group" aria-label="请哪些 Bot 来看">${bots.map(b => `<button id="rv-who-${b.id}" data-rv="who" data-id="${b.id}" aria-pressed="${draft.only.has(b.id)}">${face(b.id)}<span>${esc(b.name)} <small>${esc(runs(b))}${b.id === author ? '（起草者）' : ''}</small></span></button>`).join('')}</div>` : ''}
        ${wait ? '' : c.plan_failed ? '<p class="rvtell">这次没能自动提出视角（模型没有回答）。可以自己写，或重新提一次。</p>' : draft.seats.length ? `<p class="small muted" style="margin:0">${c.changes_only ? '只看上次的要求做到没有、改动对不对。沿用上次提了意见的视角，可以改、删、加，也可以换 Bot。' : '按这份内容现提的，可以改、删、加，也可以换 Bot。'}</p>` : ''}
        <input class="rvnote" id="rv-note" data-rv-note maxlength="1000" placeholder="这次重点看什么（可不填），例如：数字能不能复算" aria-label="这次重点看什么" value="${esc(draft.note)}">
        ${draft.seats.map((s, i) => `<section class="rvseat" data-seat="${i}"><div><input id="rv-lens-${i}" data-rv-field="lens" maxlength="40" aria-label="视角" placeholder="视角，例如：划分有没有泄漏" value="${esc(s.lens)}">
          <button class="link small" data-rv="keep" data-i="${i}" title="以后审别的内容时可以直接选">存下</button><button class="iconbtn" data-rv="drop" data-i="${i}" title="去掉" aria-label="去掉这个视角">${ic('x', 15)}</button></div>
          <textarea id="rv-looks-${i}" data-rv-field="looks_at" rows="2" maxlength="400" aria-label="具体看什么" placeholder="具体检查什么">${esc(s.looks_at)}</textarea>${s.why ? `<p class="why">${esc(s.why)}</p>` : ''}
          <div><select data-rv-field="bot_id" aria-label="由谁来看">${bots.map(b => `<option value="${b.id}"${b.id === s.bot_id ? ' selected' : ''}>${esc(b.name)} · ${esc(runs(b))}${b.id === author ? '（起草者）' : ''}</option>`).join('')}</select></div></section>`).join('')}
        ${draft.seats.length < 8 ? `<div class="rvh"><button class="btn sm2" data-rv="add">${ic('plus', 14)}加一个视角</button></div>` : ''}
        ${left.length ? `<div class="small muted">存下的视角</div><div class="rvkept">${left.map(l => `<span><button data-rv="use" data-id="${l.id}" title="${esc(l.looks_at)}">${esc(l.lens)}</button><button data-rv="forget" data-id="${l.id}" aria-label="删掉存下的「${esc(l.lens)}」">${ic('x', 12)}</button></span>`).join('')}</div>` : ''}
        ${error ? `<p class="rvtell bad" role="alert">${esc(error)}</p>` : ''}`;
      const count = new Map();
      for (const s of draft.seats) count.set(s.bot_id, (count.get(s.bot_id) || 0) + 1);
      const idle = draft.seats.length ? bots.filter(b => draft.only.has(b.id) && !count.has(b.id)) : [];
      footer(`<span>${bots.length ? draft.seats.length ? `各看各的，共 ${draft.seats.length} 次：${[...count].map(([b, n]) => esc(name(b)) + ' ' + n + ' 次').join('、')}${idle.length ? `。${idle.map(b => esc(b.name)).join('、')}还没分到视角，可以再加一个` : ''}` : wait ? '等视角提好，或自己加一个' : '先加一个视角' : kind === 'research_draft' ? '这个项目里没有可用的 Bot' : '还没有可用的 Bot'}</span>
        <button class="btn primary sm2" data-rv="start" ${busy || !draft.seats.length || !bots.length ? 'disabled' : ''}>${busy === 'start' ? '正在开始…' : wait && draft.seats.length ? '不等了，开始审议' : '开始审议'}</button>`);
    }

    /* ---------- what they said ---------- */
    function seatLine(s) {
      const n = s.opinions.length;
      const state = s.status === 'running' ? `<i class="rvspin"></i><small>正在看 ${clock(s.started_at)}</small>` : s.status === 'queued' ? '<small>排队中</small>' : s.status === 'waiting' ? '<small>等设备上线</small>'
        : s.status === 'done' ? `<small>${n ? n + ' 条意见' : '没有要改的'} · ${spent(s.started_at, new Date(s.ended_at))}</small>` : s.status === 'cancelled' ? '<small>已停止</small>'
          : `<small class="bad">没审成</small>${c.current && /^(reviewing|done)$/.test(c.status) ? `<button class="btn sm2" data-rv="retry" data-id="${s.id}" ${busy ? 'disabled' : ''}>重试</button>` : ''}`;
      return `<div title="${esc(s.looks_at)}">${face(s.bot_id)}<b>${esc(s.lens)}</b>${state}</div>`;
    }
    function card(o, m, off) {
      const words = m.words.get(o.key), edit = m.edit.has(o.key);
      return `<article class="rvo${on === o.key ? ' on' : ''}" data-key="${o.key}"><input type="checkbox" aria-label="采纳：${esc(o.problem.slice(0, 60))}" ${m.ticks.has(o.key) ? 'checked' : ''} ${off ? 'disabled' : ''}>
        <div><div class="by"><span class="rvl l${o.importance}">${LEVEL[o.importance]}</span>${face(o.seat.bot_id)}${esc(name(o.seat.bot_id))} · ${esc(o.seat.lens)}${off ? '' : `<button class="link" data-rv="edit" data-key="${o.key}">${edit ? '用原话' : '改写'}</button>`}</div>
        <blockquote>${esc(o.quote.replace(/\*\*|`|^#+ /g, ''))}</blockquote>${edit ? `<textarea class="cmta" id="rv-${o.key}" data-rv-words="${o.key}" rows="4" maxlength="4000" aria-label="改写这条意见">${esc(words ?? o.suggestion)}</textarea>` : `<p>${esc(o.problem)}</p><p class="fix">${esc(o.suggestion)}</p>`}</div></article>`;
    }
    function review() {
      const m = mine(), all = opinions(), off = !c.current || c.status === 'adopted' || !!busy, live = c.status === 'reviewing';
      const groups = new Map();
      for (const o of all) groups.set(o.place, [...(groups.get(o.place) || []), o]);
      const top = g => Math.max(...g.map(o => o.importance));
      const sorted = [...groups.values()].sort((a, b) => top(b) - top(a) || new Set(b.map(o => o.seat.id)).size - new Set(a.map(o => o.seat.id)).size || a[0].start - b[0].start);
      const urgent = all.filter(o => o.importance === 3), every = urgent.length && urgent.every(o => m.ticks.has(o.key));
      const tell = c.status === 'adopted' ? c.redo === 'failed' ? `已采纳 ${c.adopted} 条，但${name(to())}没有改成。` : `已采纳 ${c.adopted} 条，退给${name(to())}修改${c.redo === 'making' ? '，改好会通知你' : ''}。` : !c.current ? '这些意见针对上一版，不能直接采纳。' : c.status === 'stopped' ? '审议已停止，已经提出的意见仍可采纳。' : '';
      main.innerHTML = `${back()}<div class="rvh"><h3>${live ? '正在审议' : c.changes_only ? '改动的审议结果' : '审议结果'}</h3>${live && !stale() ? `<button class="link" data-rv="stop" ${busy ? 'disabled' : ''}>停止</button>` : c.current || stale() ? `<button class="link" data-rv="again" ${busy ? 'disabled' : ''}>${stale() ? '审现在这一版' : '重新审一次'}</button>` : ''}</div>
        ${tell ? `<p class="rvtell">${esc(tell)}${c.redo === 'failed' && kind !== 'research_draft' ? ` <button class="link" data-rv="resend" ${busy ? 'disabled' : ''}>再退一次</button>` : ''}</p>` : ''}<div class="rvs">${c.seats.map(seatLine).join('')}</div>
        ${live ? '<p class="small muted" style="margin:0">可以先关掉窗口，审完会通知你。</p>' : ''}
        ${all.length ? `<div class="rvh"><h3>${all.length} 条意见</h3>${off || !urgent.length ? '' : `<button class="link" data-rv="urgent">${every ? '取消' : '勾选'}「必须改」的 ${urgent.length} 条</button>`}</div>` : live ? '' : c.seats.some(s => s.status === 'done') ? `<p class="rvtell">${c.changes_only ? '审完了：要求都做到了，改动也没有带来新问题。' : '审完了，没有提出要改的地方。'}</p>` : ''}
        ${sorted.map(g => { const who = new Set(g.map(o => o.seat.id)).size; return `<div class="rvg${g.length > 1 ? ' many' : ''}">${who > 1 ? `<em>${who} 个视角都提到这一处</em>` : ''}${g.sort((a, b) => b.importance - a.importance).map(o => card(o, m, off)).join('')}</div>` }).join('')}
        ${m.own.map((w, i) => `<section class="rvseat"><div><b style="flex:1">我的意见</b><button class="iconbtn" data-rv="unown" data-i="${i}" aria-label="去掉这条">${ic('x', 15)}</button></div><textarea class="cmta" id="rv-own-${i}" data-rv-own="${i}" rows="2" maxlength="4000" aria-label="我的意见" ${off ? 'disabled' : ''}>${esc(w)}</textarea></section>`).join('')}
        ${off || m.own.length > 19 ? '' : `<div class="rvh"><button class="btn sm2" data-rv="own">${ic('plus', 14)}加一条自己的</button></div>`}
        ${error ? `<p class="rvtell bad" role="alert">${esc(error)}</p>` : ''}`;
      if (off && busy !== 'adopt') return footer('');
      const n = m.ticks.size + m.own.filter(w => w.trim()).length;
      footer(`<span>${n ? to() ? `勾选的会发给${esc(name(to()))}，${then}${live ? '；还在看的会停下' : ''}。` : '还没有负责修改的 Bot，先在生成工坊的分工里选一个。' : '勾选你同意的意见。'}</span><button class="btn primary sm2" data-rv="adopt" ${n && to() && !busy ? '' : 'disabled'}>${busy === 'adopt' ? '正在退回…' : n ? `采纳 ${n} 条，退回修改` : '采纳，退回修改'}</button>`);
    }
    /* ---------- what became of the last opinions ---------- */
    const diff = o => `<div class="rvd">${o.before ? `<div class="was">${esc(o.before)}</div>` : '<div class="gone">（原来没有）</div>'}<div${o.after ? '' : ' class="gone"'}>${o.after ? esc(o.after) : '（删掉了）'}</div></div>`;
    function versus() {
      const left = redo.adopted.filter(o => o.state === 'same').length, going = c && c.id !== redo.council_id && c.status !== 'stopped';
      main.innerHTML = `<div class="rvh"><h3>上次采纳的 ${redo.adopted.length} 条，改了没有</h3>${going ? '<button class="link" data-rv="opinions">看这次的意见</button>' : ''}</div>
        <p class="rvtell">${redo.suggested ? '改动还是原文里的建议，留不留由你在原文里逐段决定；这里先按全部留下来比。' : !redo.changes ? '交回的内容和上一版一样，没有改动。' : left ? `有 ${left} 条指的地方完全没动。` : '指到的地方都有改动。'}${redo.changes ? '这里只比对文字，改得对不对请看一眼，或让 Bot 再审。' : ''}</p>
        ${redo.adopted.map((o, i) => `<article class="rvo plain${on === 'a' + i ? ' on' : ''}" data-key="a${i}"><div><div class="by"><span class="rvl ${BECAME[o.state][0]}">${BECAME[o.state][1]}</span>${o.bot_id ? `${face(o.bot_id)}${esc(name(o.bot_id))} · ${esc(o.lens)}` : '我的意见'}</div>
          <p class="want">要求：${esc(o.asked)}</p>${o.state === 'same' ? `<blockquote>${esc(o.before)}</blockquote>` : o.state === 'own' ? '' : diff(o)}</div></article>`).join('')}
        ${redo.others.length ? `<div class="rvh"><h3>没有点名却改了的 ${redo.others.length + redo.more} 处</h3></div>${redo.others.map((o, i) => `<article class="rvo plain${on === 'b' + i ? ' on' : ''}" data-key="b${i}"><div>${diff(o)}</div></article>`).join('')}${redo.more ? `<p class="small muted">还有 ${redo.more} 处没有列出。</p>` : ''}` : ''}
        ${error ? `<p class="rvtell bad" role="alert">${esc(error)}</p>` : ''}`;
      if (going) return footer('');
      footer(redo.suggested ? `<span>先在原文里决定留下哪些改动，再审一次。</span>${go ? '<button class="btn primary sm2" data-rv="go">去原文决定</button>' : ''}`
        : `<span>${redo.changes ? '只审改动：由上次提意见的 Bot 核对，不重读没动的地方。' : ''}</span><button class="btn sm2" data-rv="whole" ${busy ? 'disabled' : ''}>整份重新审</button>${redo.changes ? `<button class="btn primary sm2" data-rv="partly" ${busy ? 'disabled' : ''}>${busy === 'partly' ? '正在准备…' : '只审改动'}</button>` : ''}`);
    }
    const footer = html => { foot.hidden = !html; foot.innerHTML = html };

    function paint() {
      if (shut) return;
      const a = document.activeElement, held = box.contains(a), id0 = main.contains(a) && a.id, sel = id0 && [a.selectionStart, a.selectionEnd], at = main.scrollTop;
      if (failed) { main.innerHTML = uiState('error', '审议院没有打开', { action: '<button class="btn sm2" data-rv="load">重试</button>' }); footer('') }
      else if (redo && compare) versus();
      else if (!c) { main.innerHTML = error ? `<p class="rvtell bad" role="alert">${esc(error)}</p>` : uiState('loading', '正在打开审议院…', { lines: 3 }); footer('') }
      else if (draft) choose();
      else review();
      main.scrollTop = at;
      const back = id0 && document.getElementById(id0);
      if (back) { back.focus({ preventScroll: true }); back.setSelectionRange?.(...sel) }
      // The button just pressed may be gone: Escape has to go on closing this window.
      else if (held && !box.contains(document.activeElement)) box.focus({ preventScroll: true });
      mark();
    }

    /* ---------- the sentences in the text ---------- */
    function ranges() {
      const root = text(), out = new Map();
      if (!root || !(redo && compare) && (!c || draft)) return out;
      const nodes = [], walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      let all = '';
      const at = [];
      for (let n = walk.nextNode(); n; n = walk.nextNode()) { nodes.push(n); const [t, where] = bare(n.data); all += t; for (const w of where) at.push([n, w]) }
      const spoken = redo && compare ? [...redo.adopted.map((o, i) => ({ key: 'a' + i, quote: o.state === 'same' ? o.before : o.after })), ...redo.others.map((o, i) => ({ key: 'b' + i, quote: o.after }))].filter(o => o.quote) : opinions();
      for (const o of spoken) {
        // Links and formulas look different once shown: then the longest piece that is there will do.
        const whole = bare(o.quote)[0], pieces = [whole, ...o.quote.split(/[\n|[\]()$]+/).map(p => bare(p)[0]).filter(p => p.length > 5).sort((a, b) => b.length - a.length)];
        const piece = pieces.find(p => p && all.includes(p));
        if (!piece) continue;
        const from = all.indexOf(piece), r = document.createRange();
        r.setStart(...at[from]); r.setEnd(at[from + piece.length - 1][0], at[from + piece.length - 1][1] + 1);
        out.set(o.key, r);
      }
      return out;
    }
    function mark(go) {
      const found = redo && compare || c && !draft && c.seats.length ? ranges() : new Map(), one = found.get(on);
      if (window.CSS?.highlights) {
        CSS.highlights.set('rv-all', new Highlight(...found.values()));
        CSS.highlights.set('rv-on', new Highlight(...(one ? [one] : [])));
      }
      if (!go || !one) return;
      const view = box.querySelector('.kbwb'), r = one.getBoundingClientRect(), v = view.getBoundingClientRect();
      view.scrollBy({ top: r.top - v.top - v.height / 3, behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' });
    }

    /* ---------- talking to the server ---------- */
    function take(next) {
      const before = c;
      c = next;
      if (!next) return;
      if (next.status !== 'ready' && next.status !== 'planning' || before && before.id !== next.id) draft = null;
      if (next.status === 'planning') draft ||= blank();
      if (next.status === 'ready' && (!draft || before.version !== next.version)) {
        // The proposals join what was already picked and written while they were being thought up.
        draft ||= blank();
        const own = draft.seats.filter(s => s.own), names = new Set(own.map(s => s.lens.trim()));
        draft.seats = [...own, ...next.seats.filter(s => !names.has(s.lens)).map(({ lens, looks_at, why, bot_id }) => ({ lens, looks_at, why, bot_id }))].slice(0, 8);
        if (!draft.seats.length) draft.seats.push(fresh());
        spread();
      }
      const keys = new Set(opinions().map(o => o.key)), m = mine();
      for (const key of m.ticks) if (!keys.has(key)) m.ticks.delete(key);
    }
    async function load() {
      failed = false; error = '';
      paint();
      try {
        const page = await API.get('/v1/reviews?' + new URLSearchParams({ kind, scope, subject_id: id }));
        if (shut) return;
        lenses = page.lenses; redo = page.redo; take(page.council);
        const old = page.council;
        // It came back changed: first what became of the opinions, before anyone reads it again.
        compare = !!redo && (!old || old.id === redo.council_id || old.status === 'stopped' && !opinions().length);
        // Not begun, and the content has changed since: those viewpoints were for other words.
        if (old && stale() && /^(planning|ready)$/.test(old.status)) take(await API.post(`/v1/reviews/${old.id}/stop`, { version: old.version }));
        if (!compare && (!old || c.status === 'stopped' && !opinions().length)) await convene(old?.note);
      } catch { failed = true }
      paint(); follow();
    }
    async function convene(note = '', changes_only = false) {
      try { take(await API.post('/v1/reviews', { kind, scope, subject_id: id, version, note, ...(changes_only ? { changes_only } : {}) })) }
      catch (e) {
        if (e.status === 409) { c = null; error = '这份内容已经处理过，或刚刚改过。请关掉窗口再打开看看。' } else throw e;
      }
    }
    async function call(what, path, body) {
      if (busy) return;
      busy = what; error = ''; paint();
      try { take(await API.post(`/v1/reviews/${c.id}/${path}`, body)); return true }
      catch (e) {
        if (e.status === 409) {
          error = '审议的状态变了，已经刷新，请再看一下。';
          try { take(await API.get('/v1/reviews/' + c.id)) } catch { /* The next look will tell. */ }
        } else error = e.status === 422 ? e.details?.reason || '内容不完整：每个视角都要有名字和检查内容。' : e.status === 404 ? '有 Bot 已停用或不能用了，请换一个。' : '没有成功，请重试。';
      } finally { busy = ''; paint(); follow() }
    }
    // Every few seconds, only while something is under way and the page is visible.
    function follow() {
      clearTimeout(timer);
      if (shut || !reading()) return;
      timer = setTimeout(async () => {
        if (!box.isConnected) return close();
        if (!document.hidden && !busy && !typing) {
          try {
            const was = JSON.stringify(c), next = await API.get('/v1/reviews/' + c.id);
            if (!busy && !typing && !shut && next.id === c.id && JSON.stringify(next) !== was) { take(next); paint() }
          } catch { /* The server may be away for a moment. */ }
        }
        follow();
      }, 2500);
    }
    const ticking = setInterval(() => { for (const t of el.querySelectorAll('[data-rv-from]')) t.textContent = spent(t.dataset.rvFrom) }, 1000);

    async function anew(what, part) {
      if (busy) return;
      busy = what; error = ''; paint();
      try { await convene('', part); compare = !c } catch { error = '没有成功，请重试。' } finally { busy = '' }
      paint(); follow();
    }
    const act = {
      load,
      go: () => go(),
      partly: () => anew('partly', true),
      whole: () => anew('whole', false),
      compare: () => { compare = true; on = null; paint() },
      opinions: () => { compare = false; on = null; paint() },
      async resend() { if (await call('resend', 'resend')) toast(`又退给${name(to())}了，改好会通知你`) },
      who: b => { const id = b.dataset.id; draft.only.delete(id) || draft.only.add(id); spread(); paint(); document.getElementById('rv-who-' + id)?.focus() },
      add: () => { draft.seats.push(fresh()); paint(); [...main.querySelectorAll('[data-rv-field=lens]')].at(-1)?.focus() },
      drop: b => { draft.seats.splice(b.dataset.i, 1); paint() },
      use: b => { const l = lenses.find(x => x.id === b.dataset.id); if (draft.seats.length < 8) draft.seats.push({ ...fresh(), lens: l.lens, looks_at: l.looks_at }); draft.seats = draft.seats.filter(s => s.lens.trim() || s.looks_at.trim()); paint() },
      async keep(b) {
        const s = draft.seats[b.dataset.i];
        if (!s.lens.trim() || !s.looks_at.trim()) return toast('先写好视角和检查内容');
        try { await API.post('/v1/reviews/lenses', { lens: s.lens, looks_at: s.looks_at }); lenses = (await API.get('/v1/reviews?' + new URLSearchParams({ kind, scope, subject_id: id }))).lenses; toast('已存下，以后可以直接选'); paint() } catch { toast('没有存下，请重试') }
      },
      async forget(b) { try { await API.req('DELETE', '/v1/reviews/lenses/' + b.dataset.id) } catch (e) { if (e.status !== 404) return toast('没有删掉，请重试') } lenses = lenses.filter(l => l.id !== b.dataset.id); paint() },
      async replan() { if (await call('replan', 'replan', { version: c.version, note: draft.note })) { draft.seats = draft.seats.filter(s => s.own && (s.lens.trim() || s.looks_at.trim())); paint() } },
      start: () => call('start', 'start', { version: c.version, note: draft.note, seats: draft.seats.map(s => ({ lens: s.lens.trim(), looks_at: s.looks_at.trim(), why: s.why, bot_id: s.bot_id })) }),
      stop: () => call('stop', 'stop', { version: c.version }),
      retry: b => call('retry', `seats/${b.dataset.id}/retry`),
      async again() {
        if (mine().ticks.size && !await uiAsk('重新审一次？现在勾选的意见不会带过去。', '重新审')) return;
        const old = c; busy = 'again'; error = ''; paint();
        try { if (reading()) take(await API.post(`/v1/reviews/${old.id}/stop`, { version: old.version })); await convene(old.note) } catch { c = old; error = '没有成功，请重试。' } finally { busy = '' }
        paint(); follow();
      },
      urgent: () => { const t = mine().ticks, u = opinions().filter(o => o.importance === 3), every = u.every(o => t.has(o.key)); for (const o of u) every ? t.delete(o.key) : t.add(o.key); paint() },
      edit: b => { const m = mine(), key = b.dataset.key, o = opinions().find(x => x.key === key); if (m.edit.delete(key)) m.words.delete(key); else { m.edit.add(key); m.words.set(key, o.suggestion); m.ticks.add(key) } paint(); document.getElementById('rv-' + key)?.focus() },
      own: () => { mine().own.push(''); paint(); document.getElementById('rv-own-' + (mine().own.length - 1))?.focus() },
      unown: b => { mine().own.splice(b.dataset.i, 1); paint() },
      async adopt() {
        const m = mine();
        const picks = [...m.ticks].map(key => { const o = opinions().find(x => x.key === key), words = m.words.get(key)?.trim(); return { seat_id: o.seat.id, index: o.index, ...(m.edit.has(key) && words ? { text: words } : {}), at: o.start } }).sort((a, b) => a.at - b.at).map(({ at, ...p }) => p);
        const done = await call('adopt', 'adopt', { version: c.version, picks, own: m.own.filter(w => w.trim()) });
        if (!done) return;
        kept.delete(c.id);
        toast(`已采纳 ${c.adopted} 条，退回给${name(to())}修改`);
        sent();
      },
    };
    el.addEventListener('click', e => {
      const b = e.target.closest('[data-rv]');
      if (b) { e.stopPropagation(); return void (b.disabled || act[b.dataset.rv](b)) }
      const o = e.target.closest('.rvo');
      if (!o || e.target.matches('input,textarea')) return;
      on = o.dataset.key;
      for (const x of el.querySelectorAll('.rvo')) x.classList.toggle('on', x === o);
      mark(true);
    });
    el.addEventListener('change', e => {
      const o = e.target.closest('.rvo'), d = e.target.dataset;
      if (o && e.target.type === 'checkbox') { const t = mine().ticks; e.target.checked ? t.add(o.dataset.key) : t.delete(o.dataset.key); paint() }
      else if (d.rvField === 'bot_id') { const s = draft.seats[e.target.closest('[data-seat]').dataset.seat]; s.bot_id = e.target.value; s.set = true; if (draft.only.size) draft.only.add(s.bot_id); paint() }
      else if (d.rvOwn !== undefined) paint();
    });
    el.addEventListener('input', e => {
      const d = e.target.dataset;
      if (d.rvField) Object.assign(draft.seats[e.target.closest('[data-seat]').dataset.seat], { [d.rvField]: e.target.value, ...(d.rvField === 'bot_id' ? {} : { own: true }) });
      else if (d.rvNote !== undefined) draft.note = e.target.value;
      else if (d.rvWords) mine().words.set(d.rvWords, e.target.value);
      else if (d.rvOwn !== undefined) { const before = mine().own[d.rvOwn].trim(); mine().own[d.rvOwn] = e.target.value; if (!before !== !e.target.value.trim()) paint() }
    });
    // Repainting in the middle of a Chinese word would lose it.
    el.addEventListener('compositionstart', () => { typing = true });
    el.addEventListener('compositionend', () => { typing = false });
    function close() {
      shut = true; clearTimeout(timer); clearInterval(ticking);
      for (const key of ['rv-all', 'rv-on']) window.CSS?.highlights?.delete(key);
      box.classList.remove('rv'); el.remove();
    }
    void load();
    return { close, repaint: () => mark(), council: () => c?.id };
  }
  return { open };
}
