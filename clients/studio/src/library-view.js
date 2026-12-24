/* RS-3. What the research library shows: the list, one entry with its links, and the forms. Text comes
 * from people and Bots, so Markdown is escaped first and only a fixed set of marks becomes elements. */
export function mountLibrary(h) {
const {API,LIVE,S,av,libraryChip:chip,libraryTitle:titleOf,esc,ic,hlq,uiState,toast,researchId,libraryKinds,libraryStates,libraryChecks,libraryTypes,libraryCurrent,
  libraryKey,libraryDoc,libraryRead,libraryFetch,libraryPaint} = h;
document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/library-view.css?v=__KB_CSS__'}));
const groups = [
  ['domain','领域文档','books','文档','背景、术语、数据集说明。标为「Bot 必读」后，Bot 开工前会先读。'],
  ['finding','发现档案','bulb','发现','实验里看到的现象、结果和问题，跟踪到有结论为止。'],
  ['claim','论文结论核验','check2','核验','把论文里的说法和自己的结果对上，标出一致或不一致。'],
  ['manual','实验手册','manual','手册','训练、提交、记录的约定，止损规则也写在这里。'],
];
const tones = {verified:'ok',resolved:'ok',consistent:'ok',open:'warn',partial:'warn',rejected:'bad',inconsistent:'bad'};
let only = 'all';
const byCode = state => new Map([...state.rows.values()].map(row => [row.code,row]));

/* ---------- list ---------- */
function mark(row) {
  const label = row.type==='claim' ? libraryChecks.get(row.status) : row.type==='finding' ? libraryStates.get(row.status) : row.onboarding ? 'Bot 必读' : '';
  return label ? `<span class="kbs ${row.type==='doc'?'bot':tones[row.status] || ''}">${label}</span>` : '';
}
/* ---------- documents a Bot drafted, waiting for a decision (m32 §4.21) ---------- */
async function readDrafts(state) {
  state.drafts = [];
  try {
    const rows = await API.get('/v1/research/candidates?scope=' + encodeURIComponent(state.scope) + '&status=pending');
    if (!libraryCurrent(state) || !Array.isArray(rows)) return;
    state.drafts = rows.filter(c => c.scope_id===state.scope && c.tool==='research.doc.draft' && researchId(c.id));
    if (state.drafts.length) libraryPaint();
  } catch { /* The proposals page reads them too. */ }
}
const author = c => LIVE.bots?.find(b => b.id===c.bot_id)?.name || 'Bot';
const deviceOf = c => { const b = LIVE.bots?.find(x => x.id===c.bot_id); return b?.runtime?.device_id || b?.home_device || '' };
const draftOf = state => state?.drafts?.find(c => 'draft:' + c.id===state.selected);
const when = at => new Date(at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
const draftRows = state => state.drafts?.length ? `<div class="kbh">${ic('bell',13)}待你确认<span class="num">${state.drafts.length}</span></div>` + state.drafts.map(c =>
  `<button class="kbi${state.selected==='draft:' + c.id?' on':''}" data-kb="draft" data-id="${c.id}"><span class="kbl"><span class="kbid">${when(c.created_at)}</span><span class="kbs warn">草稿</span></span><span class="kbt">${esc(c.title || author(c) + ' 起草的文档')}</span></button>`).join('') : '';
// The same draft is read in the library page or in a window of its own, opened from a chat. A window's
// state carries `box`; a decision taken from the chat without opening it has neither.
const paint = state => state.box ? draftPaint(state) : state.alone ? undefined : libraryPaint();
const shown = state => state.alone ? !state.box || state.box.isConnected : libraryCurrent(state);
// The server is away for some seconds during a release: read again instead of calling the draft unreadable.
async function reconnect(read,waiting) {
  for (let left = 10; ; left--) {
    try { return await read() } catch (e) { if (!left || !(e.offline || e.status>=502 && e.status<=504) || !waiting()) throw e }
    await new Promise(done => setTimeout(done,2000));
  }
}
async function openDraft(state,id) {
  const c = state.drafts?.find(x => x.id===id);
  if (!c) return;
  state.selected = 'draft:' + id; state.notice = ''; paint(state);
  if (c.proposal || c.reading) return;
  c.reading = true; c.failed = false; paint(state);
  try {
    const at = '/v1/research/candidates/' + id, query = '?scope=' + encodeURIComponent(state.scope), d = await reconnect(() => API.get(at + query),() => { if (!shown(state)) return false; c.wait = true; paint(state); return true }), p = d.proposal;
    if (d.id!==id || ![p?.name,p?.text,p?.summary].every(v => typeof v==='string')) throw Error();
    const same = d.status==='pending' ? await reconnect(() => API.get(at + '/target' + query),() => shown(state)).catch(() => null) : null; // Saving still says so when it is there.
    Object.assign(c,{same:same?.code ? same : null,diff:null,proposal:p,version:d.version,title:p.name,failed:false,created_at:d.created_at,bot_id:d.bot_id,note:d.status==='pending'?c.note:'这份草稿已经处理过了。',done:d.status!=='pending'});
  } catch { c.failed = true }
  c.reading = c.wait = false;
  if (shown(state)) paint(state);
}
function draftView(state,c) {
  const p = c.proposal, off = !p || c.busy || c.done ? 'disabled' : '', name = author(c);
  return `<div class="xdoc"><div class="xcrumb small muted">${esc(name)} 起草${c.created_at?' · ' + when(c.created_at):''}</div>
    <div class="xhead"><h2>${esc(c.title || '文档草稿')}</h2>${p?`<span class="pill2">${p.kind==='manual'?'实验手册':'领域文档'}</span>`:''}${state.alone || !p || c.done?'':`<button class="btn sm2" data-kb="council" data-id="${c.id}" style="margin-left:auto" title="请几个 Bot 从不同视角提意见">${ic('users',14)}审议院</button>`}</div>
    <div class="kbdo">${state.alone || state.rows.size?'':`<button class="btn sm2" data-kb="undraft">返回</button>`}
    ${c.same?`<button class="btn primary sm2" data-kb="update" data-id="${c.id}" ${off}>${c.busy==='update'?'正在更新…':'更新 ' + esc(c.same.code)}</button><button class="btn sm2" data-kb="copy" data-id="${c.id}" ${off}>${c.busy==='copy'?'正在保存…':'另存一份'}</button><button class="btn sm2" data-kb="diff" data-id="${c.id}" aria-pressed="${!!c.comparing}">看改动</button>`
      :`<button class="btn primary sm2" data-kb="keep" data-id="${c.id}" ${off}>${c.busy==='keep'?'正在保存…':'存进研究库'}</button>`}
    <button class="btn sm2" data-kb="back" data-id="${c.id}" aria-expanded="${!!c.back}" ${off}>${ic('pen',14)}退回修改</button>
    <button class="btn sm2" data-kb="drop" data-id="${c.id}" ${off}>不要</button></div>
    ${c.back?`<form class="kbback" data-draft-back="${c.id}"><label for="kb-back-${c.id}">哪里要改？</label>
      <textarea class="cmta" id="kb-back-${c.id}" rows="4" maxlength="4000" required placeholder="例如：第 2 节的路径说明不要写进去；谓词表补上每类的样本数">${esc(c.words || '')}</textarea>
      <div><button class="btn primary sm2" ${off}>${c.busy==='back'?'正在退回…':`退回给 ${esc(name)}`}</button><button type="button" class="btn sm2" data-kb="back" data-id="${c.id}" ${off}>取消</button><span class="small muted">意见会发到原来的对话，改好后重新交给你看。</span></div></form>`:''}
    ${c.note?`<div class="xcta" role="alert">${esc(c.note)}</div>`:''}
    ${c.same && !c.done?`<div class="kbsame">研究库里已有 <b>${esc(c.same.code)}「${esc(c.same.name)}」</b>。更新后编号和引用不变，旧版留在文档的历史版本里。<button type="button" class="link small" data-kb="merge" data-id="${c.id}" ${off}>让 ${esc(name)} 合并两份…</button></div>`:''}
    ${p && c.same && c.comparing?changes(c):p?`<div class="small muted">${esc(p.summary)}</div><div class="xbody kbmd" data-device="${esc(deviceOf(c))}">${markdown(p.text,byCode(state))}</div>`:
      c.failed?uiState('error','草稿没有读到',{action:`<button class="btn sm2" data-kb="draft" data-id="${c.id}">重试</button>`}):uiState('loading',c.wait?'暂时连不上，正在重新连接…':'正在读取草稿…',{lines:4})}</div>`;
}
// Which lines the draft takes out and puts in, with a little of what stays around them.
function changes(c) {
  c.diff ??= lineDiff(c.same.text,c.proposal.text);
  const rows = c.diff, near = rows.map((r,i) => r[0]!=='=' || rows.slice(Math.max(0,i - 2),i + 3).some(x => x[0]!=='='));
  const count = k => rows.filter(r => r[0]===k && r[1].trim()).length;
  let html = '';
  for (let i = 0; i<rows.length; i++) {
    if (!near[i]) { let n = i; while (n<rows.length && !near[n]) n++; html += `<i>${n - i} 行没有变</i>`; i = n - 1; continue }
    const [k,line] = rows[i];
    html += k==='=' ? `<p>${esc(line) || '&nbsp;'}</p>` : k==='-' ? `<del>${esc(line) || '&nbsp;'}</del>` : `<ins>${esc(line) || '&nbsp;'}</ins>`;
  }
  return `<div class="small muted">和 ${esc(c.same.code)} 相比：加了 ${count('+')} 行，去掉 ${count('-')} 行</div><div class="kbdiff">${count('+') + count('-')?html:'<p>两份内容一样。</p>'}</div>`;
}
function lineDiff(before,after) {
  const a = before.replace(/\r\n/g,'\n').split('\n'), b = after.replace(/\r\n/g,'\n').split('\n');
  let from = 0, end = 0;
  while (from<a.length && from<b.length && a[from]===b[from]) from++;
  while (end<a.length - from && end<b.length - from && a.at(-1 - end)===b.at(-1 - end)) end++;
  const x = a.slice(from,a.length - end), y = b.slice(from,b.length - end), same = l => ['=',l], out = [];
  if (x.length * y.length>4e6) out.push(...x.map(l => ['-',l]),...y.map(l => ['+',l]));
  else {
    const w = y.length + 1, t = new Uint16Array((x.length + 1) * w);
    for (let i = x.length - 1; i>=0; i--) for (let j = y.length - 1; j>=0; j--) t[i * w + j] = x[i]===y[j] ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j],t[i * w + j + 1]);
    let i = 0, j = 0;
    while (i<x.length || j<y.length) {
      if (i<x.length && j<y.length && x[i]===y[j]) { out.push(same(x[i++])); j++ }
      else if (j>=y.length || i<x.length && t[(i + 1) * w + j]>=t[i * w + j + 1]) out.push(['-',x[i++]]);
      else out.push(['+',y[j++]]);
    }
  }
  return [...a.slice(0,from).map(same),...out,...a.slice(a.length - end).map(same)];
}
const didDraft = {keep:'已存进研究库',copy:'已另存一份',update:'已更新，旧版在历史版本里',drop:'已删掉草稿',back:'已退回，改好后会重新交给你看'};
async function decideDraft(state,id,what) {
  const c = state.drafts?.find(x => x.id===id), words = c?.words?.trim();
  if (!c?.proposal || c.busy || c.done || what==='back' && !words || what==='drop' && !confirm('不要这份草稿？它不会存进研究库。')) return;
  c.busy = what; c.note = ''; paint(state);
  const send = () => API.post(`/v1/research/candidates/${id}/${{drop:'decide',back:'return'}[what] || 'apply'}`,
    {scope:state.scope,version:c.version,...(what==='drop'?{status:'rejected'}:what==='back'?{note:words}:what==='update'?{save:what,seq:c.same.seq}:what==='copy'?{save:what}:{})});
  try {
    const reply = await send().catch(async error => {
      if (error.code!=='step_up_required') throw error;
      if (!await h.stepUp()) throw {cancelled:true};
      return send();
    });
    toast(didDraft[what]);
    state.close?.();
    const page = h.library();
    if (libraryCurrent(page) && page.scope===state.scope) await libraryFetch(state.scope,reply.applied ? 'doc:' + reply.applied.doc_id : null);
    LIVE.draftsChanged?.();
    return true;
  } catch (error) {
    c.busy = false;
    c.done = error.status===409;
    c.note = error.cancelled ? '' : c.done ? '这份草稿已经处理过了。' : error.status===422 ? error.details?.reason || '没有成功：名称、正文或意见不符合要求。' : '没有成功，请重试。';
    if (c.done) LIVE.draftsChanged?.();
    if (shown(state)) paint(state);
    // Saved or changed by someone since it was opened: read again what the library has.
    if (error.status===422 && what!=='back' && what!=='drop') {
      const note = c.note;
      c.proposal = null; await openDraft(state,id); c.note = note;
      if (shown(state)) paint(state);
    }
  }
}
function compare(state,id) {
  const c = state.drafts?.find(x => x.id===id);
  if (c?.same) { c.comparing = !c.comparing; paint(state) }
}
function merge(state,id) {
  const c = state.drafts?.find(x => x.id===id);
  if (!c?.same || c.busy || c.done) return;
  c.words ||= `请把这份草稿和研究库里现有的 ${c.same.code}「${c.same.name}」合并成一份：两边独有的内容都保留，重复的只留一处，说法冲突的地方核对来源后写明。提交时注明更新 ${c.same.code}。`;
  c.back = true; paint(state);
  document.getElementById('kb-back-' + id)?.focus();
}
function toggleBack(state,id) {
  const c = state.drafts?.find(x => x.id===id);
  if (!c || c.busy || c.done) return;
  c.back = !c.back; paint(state);
  if (c.back) document.getElementById('kb-back-' + id)?.focus();
}
// What is being written survives a repaint and a cancelled form.
document.addEventListener('input',e => {
  const f = e.target.closest?.('[data-draft-back]'), c = f && draftHost(f)?.drafts?.find(x => x.id===f.dataset.draftBack);
  if (c) c.words = e.target.value;
});
document.addEventListener('submit',e => {
  const f = e.target.closest?.('[data-draft-back]');
  if (!f) return;
  e.preventDefault(); void decideDraft(draftHost(f),f.dataset.draftBack,'back');
});
let window1 = null;
LIVE.council = () => window1?.council?.council();
const draftHost = el => window1?.box?.contains(el) ? window1 : h.library();
function draftPaint(state) {
  const c = state.drafts[0], body = state.box.querySelector('.kbwb'), at = body.scrollTop, box = body.querySelector('textarea'), focus = box && box===document.activeElement && [box.selectionStart,box.selectionEnd];
  body.innerHTML = draftView(state,c); body.scrollTop = at;
  if (focus) { const next = body.querySelector('textarea'); next?.focus(); next?.setSelectionRange(...focus) }
  state.box.querySelector('[data-kb=council]').hidden = !c.proposal || c.done && !state.council;
  state.council?.repaint();
}
// Several Bots read the draft from different sides; what the owner ticks goes back to the author (0018).
let hall = null;
async function council(state) {
  const c = state.drafts[0], tab = state.box.querySelector('[data-kb=council]');
  if (state.council) { state.council.close(); state.council = null }
  else if (c.proposal && !state.opening) {
    state.opening = true;
    try {
      hall ??= import('/studio/review-council.js?v=__COUNCIL_TAG__').then(m => m.mountCouncil({LIVE,API,av,esc,ic,uiState,toast}));
      const room = await hall;
      if (!state.box.isConnected) return;
      state.council = room.open({box:state.box,text:() => state.box.querySelector('.kbmd'),kind:'research_draft',scope:state.scope,id:c.id,version:c.version,author:c.bot_id,
        sent() { state.close(); if (h.library()?.scope===state.scope && libraryCurrent(h.library())) void libraryFetch(state.scope,null); LIVE.draftsChanged?.() }});
    } catch { hall = null; toast('审议院没有打开，请重试') } finally { state.opening = false }
  }
  tab.setAttribute('aria-pressed',!!state.council);
  state.fit?.();
}
/* `what`: keep decides at once and opens only if that fails, back opens with the form for the owner's words. */
async function draftWindow(scope,id,what,movable) {
  const page = h.library(), state = {scope,alone:true,rows:page?.scope===scope ? page.rows : new Map(),drafts:[{id}]};
  if (what==='keep') {
    await openDraft(state,id);
    // The library has this document already: the owner looks and picks.
    if (state.drafts[0].same) state.drafts[0].comparing = true;
    else if (await decideDraft(state,id,'keep')) return;
  }
  window1?.close();
  const box = state.box = Object.assign(document.createElement('section'),{className:'kbwin',tabIndex:-1,innerHTML:
    `<header tabindex="0" title="按住拖动"><b>文档草稿</b><button type="button" class="btn sm2" data-kb="council" aria-pressed="false" title="请几个 Bot 从不同视角提意见" hidden>${ic('users',14)}审议院</button><button type="button" class="iconbtn" data-kb="close" aria-label="关闭">${ic('x',16)}</button></header><div class="kbwb scroll"></div>`});
  box.setAttribute('role','dialog'); box.setAttribute('aria-label','文档草稿');
  state.close = () => { state.council?.close(); box.remove(); if (window1===state) window1 = null };
  window1 = state;
  document.body.append(box);
  const put = movable(box,'header',() => {});
  // Wider with the council beside the text, so it is placed again; a size set by hand is let go.
  (state.fit = () => { box.style.width = box.style.height = ''; if (innerWidth>760) put((innerWidth - box.offsetWidth) / 2,(innerHeight - box.offsetHeight) / 2) })();
  box.addEventListener('click',e => {
    const b = e.target.closest('button[data-kb]');
    if (b?.dataset.kb==='close') state.close(); else if (b?.dataset.kb==='council') void council(state); else if (b) act(b,state);
  });
  box.addEventListener('keydown',e => { if (e.key==='Escape') { e.stopPropagation(); state.close() } });
  if (what==='back') state.drafts[0].back = true;
  draftPaint(state); box.focus({preventScroll:true});
  await openDraft(state,id);
  if (what==='back') document.getElementById('kb-back-' + id)?.focus();
  if (what==='council') await council(state);
}
function list(state) {
  if (state.error) return '';
  if (!state.loading && !state.drafts) void readDrafts(state);
  if (!state.rows.size) return draftRows(state);
  const q = S.xq.kb.trim().toLowerCase(), all = [...state.rows.values()];
  const rows = all.filter(row => [row.code,row.title,row.text,row.anchor,row.verified ? row.summary : '',libraryKinds.get(row.kind),
    libraryStates.get(row.status),libraryChecks.get(row.status)].join(' ').toLowerCase().includes(q));
  const have = groups.filter(([key]) => all.some(row => row.group===key));
  if (only!=='all' && !have.some(([key]) => key===only)) only = 'all';
  const chips = have.length > 1 ? `<div class="kbf" role="group" aria-label="筛选">${[['all','全部'],...have.map(g => [g[0],g[3]])].map(([key,label]) =>
    `<button data-kb="only" data-id="${key}" aria-pressed="${only===key}">${label}</button>`).join('')}</div>` : '';
  return draftRows(state) + chips + (groups.map(([key,label,icon]) => {
    const items = only==='all' || only===key ? rows.filter(row => row.group===key) : [];
    return items.length ? `<div class="kbh">${ic(icon,13)}${label}<span class="num">${items.length}</span></div>` + items.map(row =>
      `<button class="kbi${state.selected===libraryKey(row)?' on':''}" data-library-entry="${libraryKey(row)}"><span class="kbl">
       <span class="kbid">${hlq(row.code,q)}</span>${mark(row)}</span><span class="kbt">${hlq(titleOf(row),q)}</span></button>`).join('') : '';
  }).join('') || `<p class="small muted">没有找到${q?`「${esc(S.xq.kb.trim())}」`:'内容'}。</p>`);
}

/* ---------- Markdown ---------- */
const mathReady = () => libraryPaint();
/*@MARKDOWN@*/

/* ---------- one entry ---------- */
const canStudy = (state,row) => LIVE.on && S.ws==='research' && libraryCurrent(state) && h.researchProjects.has(state.scope) &&
  !!row && row===state.rows.get(state.selected) && (row.group==='domain' || row.group==='finding');
// Private learning references are opt-in. Never merge them into the project
// backlink feed or carry the response into another selection.
function studyHtml(state,row) {
  if (!canStudy(state,row)) return '';
  const q = state.study?.row===row ? state.study : null;
  const links = q?.items?.map((c,i) => {
    if (!h.learning().bookForChapter(c)) return '';
    const title = esc(`${c.book_title} · 第 ${c.chapter_idx+1} 章 ${c.chapter_title} · 材料修订 ${c.revision}`);
    return `<button class="lk lk-doc" data-library-chapter="${i}" title="${title}">${ic('book',13)}<span class="lsub">${title}</span></button>`;
  }).join('');
  const status = q?.error || (q?.items?.length && !links) ? '无法读取学习章节，请稍后重试。' :
    q?.items?.length===0 ? '暂无引用此材料的学习章节。' : q?.items?.length===50 ? '最多显示 50 条' : '';
  return `<div class="xblrow"><span class="small muted">我的学习</span><div class="lks">
    <button class="link small" data-library-study ${q?.busy?'disabled':''}>${q?.busy?'正在读取…':q?'重新查询':'查询引用章节'}</button>
    ${links||''}<span class="small muted" role="status">${status}</span></div></div>`;
}
async function study(state,row,index) {
  if (!canStudy(state,row) || state.study?.busy) return;
  const open = index!==undefined, q = open ? state.study : {row};
  if (!q || q.row!==row) return;
  const item = q.items?.[index], owner = LIVE.uid;
  state.study = q; q.busy = true; libraryPaint();
  const active = () => state.study===q && LIVE.uid===owner && canStudy(state,row);
  try {
    const runtime = await h.activateLearning();
    if (!active()) return;
    if (!runtime.canQueryChapters()) throw Error();
    await runtime.learningOwner(owner);
    if (!active()) return;
    if (open) {
      const book = item && runtime.bookForChapter(item);
      if (!book) throw Error();
      await runtime.openLiveBook(book,item.chapter_idx,item.chapter_id);
      return;
    }
    const items = await API.get(h.chaptersPath + encodeURIComponent(state.scope) + '&kind=' + row.type + '&key=' + row.id);
    if (!active()) return;
    await runtime.learningOwner(owner);
    if (!active()) return;
    if (!Array.isArray(items) || items.length>50 || !items.every(c => researchId(c?.book_id) && researchId(c.chapter_id) &&
        researchId(c.source_id) && h.researchRevision(c.revision) && Number.isSafeInteger(c.chapter_idx) && c.chapter_idx>=0 &&
        typeof c.book_title==='string' && typeof c.chapter_title==='string')) throw Error();
    q.items = items;
  } catch { q.items = []; q.error = true }
  finally { q.busy = false; if (active()) libraryPaint() }
}
// Without research-refs.js the entry still says what refers to it.
async function libraryBacklinks(state,row) {
  row.links = null;
  try {
    const operation = 'research.backlinks';
    const result = await API.post('/v1/research/lookup',{scope:state.scope,operation,kind:row.type,id:row.id});
    if (!libraryCurrent(state)) return;
    if (result.operation !== operation || result.scope !== state.scope || !Array.isArray(result.items))
      throw new Error('links');
    row.links = result.items.filter(item => researchId(item.id) && libraryTypes.has(item.kind) &&
      (!item.scope_id || item.scope_id === state.scope));
  } catch { row.links = false }
  if (libraryCurrent(state)) libraryPaint();
}
function links(state,row) {
  const grouped = new Map();
  for (const item of row.links || []) {
    let html;
    if (item.kind==='variant') {
      const v = h.liveResearchVariant(item.id);
      if (!v) continue;
      html = `<button class="lk lk-var" data-library-variant="${item.id}"><span class="lsub">${esc(v.idea + '/' + v.slug)}</span></button>`;
    } else if (['doc','finding','claim'].includes(item.kind)) {
      const target = state.rows.get(item.kind + ':' + item.id);
      if (!target) continue;
      html = chip(target);
    } else html = `<span class="lk"><span class="lsub">${esc(item.code || item.title || item.id.slice(0,8))}</span></span>`;
    const label = libraryTypes.get(item.kind);
    if (!grouped.has(label)) grouped.set(label,new Set());
    grouped.get(label).add(html);
  }
  const found = [...grouped].map(([label,items]) =>
    `<div class="xblrow"><span class="small muted">${label}</span><div class="lks">${[...items].join('')}</div></div>`).join('');
  const codes = new Set([...((row.text || '').matchAll(/\[\[\s*([DFMC]-\d{1,4})\s*\]\]/g))].map(match => match[1]));
  const mentions = [...state.rows.values()].filter(r => r!==row && codes.has(r.code));
  // research-refs.js puts the whole list here, both ways; without it the backlinks alone are shown.
  return (mentions.length ? `<section><h3>文内提及</h3><div class="lks">${mentions.map(chip).join('')}</div></section>` : '') +
    `<section class="xbl"><h4>${ic('backlink',14)}关联</h4><div data-refs-of="${row.type}:${row.id}">${found || (row.links===false ? '<p class="small muted">反向链接读取失败，请刷新重试。</p>' :
      row.links ? '<p class="small muted">还没有别的条目引用它。</p>' : uiState('loading','正在读取反向链接…',{compact:true}))}</div>${studyHtml(state,row)}</section>`;
}
const seg = (name,rows,value,busy) => `<div class="seg2" role="group" aria-label="${name==='check'?'核验状态':'处理状态'}">${[...rows].map(([key,label]) =>
  `<button aria-pressed="${key===value}" data-library-${name}="${key}" ${busy?'disabled':''}>${label}</button>`).join('')}</div>`;

function start(state,refresh,notice) {
  return `<div class="xdoc">${notice}<div class="kb0"><header><h2>当前项目尚无研究资料。</h2>
    <p>从下面任选一类开始。正文里写 [[D-01]]、[[F-01]] 这样的编号，就会互相链接。也可以在对话里让研究伙伴起草一份，写好后会出现在这里等你确认。</p></header>
    ${state.drafts?.length?`<div class="kbdraft">${draftRows(state)}</div>`:''}
    <div class="kbcards">${groups.map(([key,label,icon,,about]) => `<button data-kb="new" data-id="${key}"><b>${ic(icon,17)}${label}</b><span>${about}</span><em>${ic('plus',13)}新建</em></button>`).join('')}</div>
    <div>${refresh}</div></div></div>`;
}
function detail(state) {
  const row = state?.rows.get(state.selected), busy = state?.loading || state?.saving;
  const refresh = `<button class="btn sm2" data-library-refresh ${busy?'disabled':''} title="刷新" aria-label="刷新">${ic('refresh',14)}${row?'':'刷新'}</button>`;
  const notice = state?.notice ? `<div class="xcta" role="alert">${esc(state.notice)}</div>` : '';
  if (!row) {
    const draft = draftOf(state);
    if (draft) return draftView(state,draft);
    if (state && !state.loading && !state.error && !state.rows.size) return start(state,refresh,notice);
    const view = !h.liveResearchScope() ? uiState('pick','请选择科研项目',{icon:'flask'}) :
      !state || state.loading && !state.rows.size ? uiState('loading','正在读取研究库…',{lines:5}) :
      state.error ? uiState('error','研究库读取失败，请刷新重试。',{action:refresh}) : uiState('pick','请从列表选择条目。',{icon:'books'});
    return `<div class="xdoc">${notice}${view}</div>`;
  }
  const doc = libraryDoc(row), codes = byCode(state), title = titleOf(row);
  let body = doc && row.unavailable ? '<p class="muted">无法读取已保存的文档快照。</p>' : doc && row.text===undefined ? uiState('loading','正在读取正文…',{lines:4}) : '';
  if (!body) {
    // The first heading usually repeats the title above it.
    const first = /^\s*#\s+(.+?)\s*(?:\n|$)/.exec(row.text), text = first && first[1]===title ? row.text.slice(first[0].length) : row.text;
    body = !text.trim() ? `<p class="muted">${doc?'空白文档':'暂无说明'}</p>` : row.format==='richtext' ?
      `<div class="kbpre">${text.split(/(\[\[\s*[DFMC]-\d{1,4}\s*\]\])/).map((part,i) => { const to = i % 2 && codes.get(part.replace(/[[\]\s]/g,'')); return to ? chip(to) : esc(part) }).join('')}</div>` : markdown(text,codes);
  }
  const editable = !doc || row.format==='markdown' && row.text!==undefined;
  const facts = [row.type==='finding' && ['类型',libraryKinds.get(row.kind)],row.paper && ['论文',esc(row.paper)],row.anchor && ['论文位置',esc(row.anchor)]].filter(Boolean);
  const status = row.type==='claim' ? seg('check',libraryChecks,row.status,state.saving) : row.type==='finding' ? seg('state',libraryStates,row.status,state.saving) : '';
  return `<div class="xdoc"><div class="xcrumb small muted">${groups.find(([key]) => key===row.group)[1]} · ${esc(row.code)}</div>
    <div class="xhead"><h2>${esc(title)}</h2>${row.onboarding?'<span class="pill2 bot">Bot 必读</span>':''}<span class="xhact">
    ${row.group==='manual' && row.code==='M-04' ? '<button class="btn sm2" data-open-rules="stop">止损规则</button><button class="btn sm2" data-open-rules="auto">自动处理</button>' : ''}
    ${editable && row.type!=='claim' ? `<button class="btn sm2" data-kb="edit" ${busy?'disabled':''}>${ic('pen',14)}编辑</button>` : row.type==='claim' ? `<button class="btn sm2" data-kb="edit" ${busy?'disabled':''}>${ic('pen',14)}写说明</button>` : ''}
    <button class="btn sm2" data-kb="new" data-id="${row.group}">${ic('plus',14)}新建</button>${refresh}</span></div>${notice}
    ${doc && row.verified && (row.stale || row.summary) ? `<div class="small muted">${[row.stale && '有更新尚未生成快照',row.summary && esc(row.summary)].filter(Boolean).join(' · ')}</div>` : ''}
    <div class="kbg"><div class="xbody kbmd">${body}</div>
    ${status || facts.length ? `<section class="kbst">${status}${facts.length?`<dl>${facts.map(([k,v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>`:''}</section>` : ''}${links(state,row)}</div></div>`;
}

/* ---------- changes ---------- */
async function save(state,row,change) {
  const kind = row?.type, rows = kind==='claim' ? libraryChecks : libraryStates;
  if (!libraryCurrent(state) || state.saving || !['claim','finding'].includes(kind) || !rows.has(change) || change===row.status) return;
  state.saving = true; state.notice = ''; libraryPaint();
  try {
    const body = {version:row.version,status:change};
    if (kind==='claim') body.note = row.text;
    const saved = libraryRead(kind,await API.patch(`/v1/research/${kind}s/${row.id}`,body),state.scope);
    if (!libraryCurrent(state)) return;
    if (saved.id!==row.id || saved.version<=row.version || saved.status!==change) throw new Error(kind);
    saved.links = row.links;
    state.rows.set(libraryKey(row),saved);
    state.saving = false;
    libraryPaint();
  } catch (error) {
    if (!libraryCurrent(state)) return;
    const what = kind==='claim' ? '核验' : '发现';
    await libraryFetch(state.scope,state.selected,null,error?.status===409 ? `${what}已被修改，请核对最新状态后重新选择。` : `无法确认${what}结果，请核对最新状态。`);
  }
}

const create = (state,key) => key==='finding' ? findingForm(state) : key==='claim' ? claimForm(state) : docForm(state,null,key);
function form(state,title,fields,submit,making = '') {
  const el = document.createElement('dialog');
  el.className = 'rdlg kbd'; el.setAttribute('aria-label',title);
  el.innerHTML = `<form><header><h2>${esc(title)}</h2><button class="iconbtn sm" type="button" data-close aria-label="关闭">${ic('x',15)}</button></header>
    ${making ? `<div class="seg2" role="group" aria-label="新建哪一类">${groups.map(([key,label]) => `<button type="button" data-make="${key}" aria-pressed="${key===making}">${label}</button>`).join('')}</div>` : ''}
    ${fields}<p class="small" role="alert" data-error></p><footer><button type="button" class="btn sm2" data-close>取消</button><button class="btn primary sm2" type="submit">保存</button></footer></form>`;
  document.body.append(el);
  const f = el.querySelector('form'), send = f.querySelector('[type=submit]'), fail = text => { el.querySelector('[data-error]').textContent = text };
  let busy = false, changed = false;
  const leave = () => !busy && (!changed || confirm('还没有保存，确定关闭吗？')) && (el.close(),true);
  el.querySelectorAll('[data-make]').forEach(b => { b.onclick = () => { if (b.dataset.make!==making && leave()) create(state,b.dataset.make) } });
  f.oninput = () => { changed = true };
  el.querySelectorAll('[data-close]').forEach(b => { b.onclick = leave });
  el.oncancel = e => { e.preventDefault(); leave() };
  el.onclose = () => el.remove();
  f.onsubmit = async e => {
    e.preventDefault();
    if (busy) return;
    if (state.scope!==h.liveResearchScope()) return fail('项目已切换，请关闭后重新打开。');
    busy = send.disabled = true; send.textContent = '正在保存…'; fail('');
    try {
      const key = await submit(Object.fromEntries(new FormData(f)));
      changed = busy = false; el.close(); toast('已保存'); LIVE.refsChanged?.();
      if (state.scope===h.liveResearchScope()) await libraryFetch(state.scope,key);
    } catch (error) {
      fail(error.status===409 ? '内容在别处改过了。请复制你的改动，关闭后刷新，再重新编辑。' : error.status===422 ? '请检查标题和长度。' :
        error.status===403 ? '当前账号没有写入权限。' : '没有确认保存，请重试。');
    } finally { busy = send.disabled = false; send.textContent = '保存' }
  };
  const view = f.querySelector('[data-preview]');
  if (view) view.onclick = () => {
    const area = f.elements.text, page = f.querySelector('.pv'), show = page.hidden;
    if (show) page.innerHTML = markdown(area.value,byCode(state)) || '<p class="muted">还没有内容</p>';
    page.hidden = !show; area.hidden = show; view.textContent = show ? '继续编辑' : '预览'; view.setAttribute('aria-pressed',show);
  };
  // References in the preview are for reading, they do not leave the form.
  el.onclick = e => { if (e.target.closest('.pv button')) e.preventDefault() };
  el.showModal();
  return f;
}
const field = (label,control,hint = '') => `<label>${label}${control}${hint?`<span class="small muted">${hint}</span>`:''}</label>`;
const input = (name,value,max,extra = '') => `<input class="field" name="${name}" maxlength="${max}" value="${esc(value)}" autocomplete="off" ${extra}>`;
const select = (name,rows,value) => `<select class="field" name="${name}">${[...rows].map(([k,l]) => `<option value="${k}" ${k===value?'selected':''}>${l}</option>`).join('')}</select>`;
const writer = (label,value,max) => `<div class="edh"><span>${label}<span class="small"> · 支持 Markdown、$公式$，输入 [[ 引用条目</span></span><button type="button" class="btn sm2" data-preview aria-pressed="false">预览</button></div>
  <textarea class="cmta" name="text" maxlength="${max}" aria-label="${label}">${esc(value)}</textarea><div class="pv kbmd" hidden></div>`;
const must = value => { if (!value.trim()) throw {status:422}; return value.trim() };

function docForm(state,row,kind) {
  const manual = (row?.group || kind)==='manual';
  let made = null;
  form(state,row ? '编辑' + (manual?'手册':'文档') : manual ? '新建实验手册' : '新建领域文档',
    (row ? '' : field('标题',input('name','',200,`required placeholder="${manual?'例如：提交实验到队列':'例如：3DSSG 数据集说明'}"`))) +
    `<div class="two">${field('一句话摘要',input('summary',row?.summary || '',1000,'placeholder="列表和 Bot 都会看到"'))}
     <label class="chk"><input type="checkbox" name="onboarding" ${row?.onboarding?'checked':''}>Bot 开工前必读</label></div>` +
    writer('正文',row?.text || '',200000),
    async v => {
      const extra = {summary:v.summary.trim(),bot_onboarding:v.onboarding==='on'};
      if (row) {
        if (extra.summary!==row.summary || extra.bot_onboarding!==row.onboarding) {
          const next = await API.patch('/v1/research/docs/' + row.id,{version:row.version,...extra});
          Object.assign(row,{version:next.version,summary:extra.summary,onboarding:extra.bot_onboarding});
        }
        if (v.text!==row.text) await API.req('PUT','/v1/documents/' + row.entry + '/text',{seq:row.seq,text:v.text});
        return libraryKey(row);
      }
      // A second try continues with the document the first one made.
      if (!made) made = {...await API.post('/v1/documents',{scope_id:state.scope,name:must(v.name),format:'markdown',text:v.text}),text:v.text};
      else if (made.text!==v.text) made = {...await API.req('PUT','/v1/documents/' + made.id + '/text',{seq:made.seq,text:v.text}),text:v.text};
      return 'doc:' + (await API.post('/v1/research/docs',{scope:state.scope,entry_id:made.id,kind:manual?'manual':'domain',...extra})).id;
    },row ? '' : kind);
}
// Experiments of this project a finding can rest on; "used by" on the variant then leads back here.
function proofs() {
  const research = h.variants?.(), rows = research?.variants ? [...research.variants.values()] : [];
  return rows.length ? field('依据的实验',select('proof',[['','不关联'],...rows.map(v => [v.id,esc(`${research.ideas.get(v.idea_id)?.slug || ''} / ${v.slug} · ${v.title}`)])],''),'选填，之后能从这个变体反查到发现') : '';
}
function findingForm(state,row) {
  form(state,row ? '编辑发现' : '新建发现',
    `<div class="two">${field('标题',input('title',row?.title || '',200,'required placeholder="一句话说清看到了什么"'))}${field('类型',select('kind',libraryKinds,row?.kind || 'phenomenon'))}</div>` + (row ? '' : proofs()) +
    writer('描述',row?.text || '',20000),
    async v => {
      const body = {kind:v.kind,title:must(v.title),body:v.text};
      const saved = row ? await API.patch('/v1/research/findings/' + row.id,{version:row.version,...body}) : await API.post('/v1/research/findings',{scope:state.scope,...body,...(v.proof ? {evidence:[{kind:'variant',id:v.proof}]} : {})});
      return 'finding:' + saved.id;
    },row ? '' : 'finding');
}
function claimForm(state,row) {
  if (row) return void form(state,'核验说明',`<p class="small muted" style="margin:0">${esc(row.title)}</p>` + writer('我们的结果与依据',row.text,4000),
    async v => 'claim:' + (await API.patch('/v1/research/claims/' + row.id,{version:row.version,status:row.status,note:v.text})).id);
  let papers = [];
  const f = form(state,'新建论文核验',
    field('论文结论',`<textarea class="cmta" name="statement" rows="3" maxlength="1000" required placeholder="论文里的原话，或一句话概括"></textarea>`) +
    `<div class="two">${field('论文',input('paper','',200,'required list="kb-papers" placeholder="选择或填写论文名"') + '<datalist id="kb-papers"></datalist>')}${field('位置',input('anchor','',200,'placeholder="例如：表 2、第 4.3 节"'))}</div>`,
    async v => {
      // A paper that is here is linked itself, so the reader and the claim lead to each other.
      const paper = must(v.paper), own = papers.find(p => p.title.slice(0,200)===paper && (!p.scope_id || p.scope_id===state.scope));
      return 'claim:' + (await API.post('/v1/research/claims',{scope:state.scope,paper_kind:own ? 'record' : 'library',paper_id:own?.id || paper,statement:must(v.statement),anchor:v.anchor.trim()})).id;
    },'claim');
  API.get('/v1/papers').then(rows => { papers = rows; f.querySelector('datalist').innerHTML = rows.map(p => `<option value="${esc(p.title.slice(0,200))}">`).join('') }).catch(() => {});
}
function act(button,state,row) {
  const {kb,id,libraryCheck,libraryState,libraryChapter} = button.dataset;
  if (button.hasAttribute('data-library-study') || libraryChapter!==undefined) return void study(state,row,libraryChapter);
  if (libraryCheck || libraryState) return void save(state,row,libraryCheck || libraryState);
  if (kb==='draft') return void openDraft(state,id);
  if (['keep','drop','update','copy'].includes(kb)) return void decideDraft(state,id,kb);
  if (kb==='diff') return compare(state,id);
  if (kb==='merge') return merge(state,id);
  if (kb==='back') return toggleBack(state,id);
  if (kb==='council') return void h.draftWindow(state.scope,id,'council').catch(() => toast('审议院没有打开，请重试'));
  if (kb==='undraft') { state.selected = null; return libraryPaint() }
  if (kb==='only') { only = id; return libraryPaint() }
  if (kb==='new') return void create(state,id);
  if (kb==='edit' && row) return row.type==='finding' ? findingForm(state,row) : row.type==='claim' ? claimForm(state,row) : docForm(state,row);
}
return {backlinks:libraryBacklinks,list,detail,act,canStudy,draftWindow};
}
