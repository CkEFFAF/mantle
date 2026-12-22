/* RS-3. What the research library shows: the list, one entry with its links, and the forms. Text comes
 * from people and Bots, so Markdown is escaped first and only a fixed set of marks becomes elements. */
export function mountLibrary(h) {
const {API,LIVE,S,libraryChip:chip,libraryTitle:titleOf,esc,ic,hlq,uiState,toast,researchId,libraryKinds,libraryStates,libraryChecks,libraryTypes,libraryCurrent,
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
const draftOf = state => state?.drafts?.find(c => 'draft:' + c.id===state.selected);
const when = at => new Date(at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
const draftRows = state => state.drafts?.length ? `<div class="kbh">${ic('bell',13)}待你确认<span class="num">${state.drafts.length}</span></div>` + state.drafts.map(c =>
  `<button class="kbi${state.selected==='draft:' + c.id?' on':''}" data-kb="draft" data-id="${c.id}"><span class="kbl"><span class="kbid">${when(c.created_at)}</span><span class="kbs warn">草稿</span></span><span class="kbt">${esc(c.title || author(c) + ' 起草的文档')}</span></button>`).join('') : '';
async function openDraft(state,id) {
  const c = state.drafts?.find(x => x.id===id);
  if (!c) return;
  state.selected = 'draft:' + id; state.notice = ''; libraryPaint();
  if (c.proposal) return;
  try {
    const d = await API.get('/v1/research/candidates/' + id + '?scope=' + encodeURIComponent(state.scope)), p = d.proposal;
    if (d.id!==id || ![p?.name,p?.text,p?.summary].every(v => typeof v==='string')) throw Error();
    Object.assign(c,{proposal:p,version:d.version,title:p.name,failed:false});
  } catch { c.failed = true }
  if (libraryCurrent(state)) libraryPaint();
}
function draftView(state,c) {
  const p = c.proposal, off = !p || c.busy ? 'disabled' : '';
  return `<div class="xdoc"><div class="xcrumb small muted">${esc(author(c))} 起草 · ${when(c.created_at)}</div>
    <div class="xhead"><h2>${esc(c.title || '文档草稿')}</h2>${p?`<span class="pill2">${p.kind==='manual'?'实验手册':'领域文档'}</span>`:''}<span class="xhact">
    ${state.rows.size?'':`<button class="btn sm2" data-kb="undraft">返回</button>`}<button class="btn sm2" data-kb="drop" data-id="${c.id}" ${off}>不要</button>
    <button class="btn primary sm2" data-kb="keep" data-id="${c.id}" ${off}>${c.busy?'正在保存…':'存进研究库'}</button></span></div>
    ${c.note?`<div class="xcta" role="alert">${esc(c.note)}</div>`:''}
    ${p?`<div class="small muted">${esc(p.summary)}</div><div class="xbody kbmd">${markdown(p.text,byCode(state))}</div>`:
      c.failed?uiState('error','草稿没有读到',{action:`<button class="btn sm2" data-kb="draft" data-id="${c.id}">重试</button>`}):uiState('loading','正在读取草稿…',{lines:4})}</div>`;
}
async function decideDraft(state,id,keep) {
  const c = state.drafts?.find(x => x.id===id);
  if (!c?.proposal || c.busy || !keep && !confirm('不要这份草稿？它不会存进研究库。')) return;
  c.busy = true; c.note = ''; libraryPaint();
  const send = () => API.post(`/v1/research/candidates/${id}/${keep?'apply':'decide'}`,{scope:state.scope,version:c.version,...(keep?{}:{status:'rejected'})});
  try {
    const reply = await send().catch(async error => {
      if (error.code!=='step_up_required') throw error;
      if (!await h.stepUp()) throw {cancelled:true};
      return send();
    });
    toast(keep ? '已存进研究库' : '已删掉草稿');
    if (libraryCurrent(state)) await libraryFetch(state.scope,keep ? 'doc:' + reply.applied.doc_id : null);
  } catch (error) {
    c.busy = false;
    c.note = error.cancelled ? '' : error.status===409 ? '这份草稿已经处理过了，请刷新。' : error.status===422 ? error.details?.reason || '没有存进去：名称或正文不符合要求。' : '没有成功，请重试。';
    if (libraryCurrent(state)) libraryPaint();
  }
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
let math = window.katex || null, mathWait = null;
function needMath() {
  mathWait ??= new Promise((ok,no) => {
    const root = '/studio/katex-__KATEX__/';
    document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:root + 'katex.min.css'}),
      Object.assign(document.createElement('script'),{src:root + 'katex.min.js',onload:ok,onerror:no}));
  }).then(() => { math = window.katex; libraryPaint() },() => {});
}
function tex(source,display) {
  if (!math) { needMath(); return `<code>${esc(source)}</code>` }
  try { return math.renderToString(source,{displayMode:display,throwOnError:true,strict:'ignore',trust:false,maxExpand:1000,maxSize:30}) }
  catch { return `<code>${esc(source)}</code>` }
}
// Code, formulas, links and references are set aside first, so emphasis never reaches into them.
function inline(text,codes) {
  const kept = [], keep = html => `\u0001${kept.push(html) - 1}\u0002`;
  const out = esc(text.replace(/[\u0001\u0002]/g,'')
    .replace(/`([^`]+)`/g,(_,t) => keep(`<code>${esc(t)}</code>`))
    .replace(/(?<![\\$])\$(?!\s)((?:[^$\\\n]|\\.)+?)(?<!\s)\$(?!\d)/g,(_,t) => keep(tex(t,false)))
    .replace(/\[\[\s*([DFMC]-\d{1,4})\s*\]\]/g,(all,code) => codes.has(code) ? keep(chip(codes.get(code))) : all)
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,(_,name,url) => keep(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow">${esc(name)}</a>`)))
    .replace(/\*\*([^*]+)\*\*/g,'<b>$1</b>').replace(/(?<!\*)\*([^*\s][^*]*)\*(?!\*)/g,'<i>$1</i>').replace(/~~([^~]+)~~/g,'<s>$1</s>');
  return out.replace(/\u0001(\d+)\u0002/g,(_,n) => kept[n]);
}
const cells = line => line.trim().replace(/^\||\|$/g,'').split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g,'|'));
function markdown(text,codes) {
  const lines = text.replace(/\r\n/g,'\n').split('\n'), out = [], open = [];
  let para = [], quote = [];
  const lists = to => { while (open.length > to) out.push(`</li></${open.pop().kind}>`) };
  const flush = () => {
    if (para.length) out.push(`<p>${para.map(line => inline(line,codes)).join('<br>')}</p>`);
    if (quote.length) out.push(`<blockquote>${markdown(quote.join('\n'),codes)}</blockquote>`);
    para = []; quote = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i], item = /^(\s*)(?:[-*+]|(\d+)[.)])\s+(.*)$/.exec(line), head = /^(#{1,6})\s+(.*?)\s*#*$/.exec(line);
    const fence = /^\s*(```|~~~)/.exec(line);
    if (quote.length && line[0]!=='>') flush();
    if (fence) {
      flush(); const code = [];
      while (++i < lines.length && !lines[i].trim().startsWith(fence[1])) code.push(lines[i]);
      out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
    } else if (/^\s*\$\$/.test(line)) {
      flush(); let body = line.trim().slice(2);
      while (!body.trimEnd().endsWith('$$') && i + 1 < lines.length) body += '\n' + lines[++i];
      out.push(`<div class="kbtw">${tex(body.trimEnd().replace(/\$\$$/,''),true)}</div>`);
    } else if (!line.trim()) { flush(); if (!/^\s*(?:[-*+]|\d+[.)])\s/.test(lines[i + 1] || '')) lists(0) }
    else if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flush(); lists(0); out.push('<hr>') }
    else if (head) { flush(); lists(0); const n = Math.min(5,head[1].length + 2); out.push(`<h${n}>${inline(head[2],codes)}</h${n}>`) }
    else if (line[0]==='>') { if (para.length) flush(); lists(0); quote.push(line.replace(/^>\s?/,'')) }
    else if (item) {
      flush(); const deep = item[1].replace(/\t/g,'    ').length, kind = item[2] ? 'ol' : 'ul';
      while (open.length && open.at(-1).deep > deep) lists(open.length - 1);
      if (open.length && open.at(-1).deep===deep && open.at(-1).kind===kind) out.push('</li><li>');
      else { if (open.at(-1)?.deep===deep) lists(open.length - 1); open.push({deep,kind}); out.push(`<${kind}${kind==='ol' && item[2]!=='1'?` start="${+item[2]}"`:''}><li>`) }
      out.push(inline(item[3].replace(/^\[( |x|X)\]\s/,(_,x) => x===' '?'☐ ':'☑ '),codes));
    } else if (/\|/.test(line) && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[i + 1] || '')) {
      flush(); lists(0); const top = cells(line), rows = []; i++;
      while (i + 1 < lines.length && lines[i + 1].includes('|')) rows.push(cells(lines[++i]));
      out.push(`<div class="kbtw"><table><thead><tr>${top.map(c => `<th>${inline(c,codes)}</th>`).join('')}</tr></thead><tbody>${rows.map(r =>
        `<tr>${top.map((_,n) => `<td>${inline(r[n] || '',codes)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
    } else if (open.length && /^\s/.test(line)) out.push('<br>' + inline(line.trim(),codes));
    else { lists(0); para.push(line) }
  }
  flush(); lists(0);
  return out.join('');
}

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
  return (mentions.length ? `<section><h3>文内提及</h3><div class="lks">${mentions.map(chip).join('')}</div></section>` : '') +
    `<section class="xbl"><h4>${ic('backlink',14)}反向链接</h4>${found || (row.links===false ? '<p class="small muted">反向链接读取失败，请刷新重试。</p>' :
      row.links ? '<p class="small muted">还没有别的条目引用它。</p>' : uiState('loading','正在读取反向链接…',{compact:true}))}${studyHtml(state,row)}</section>`;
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
      changed = busy = false; el.close(); toast('已保存');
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
const writer = (label,value,max) => `<div class="edh"><span>${label}<span class="small"> · 支持 Markdown、$公式$、[[F-01]]</span></span><button type="button" class="btn sm2" data-preview aria-pressed="false">预览</button></div>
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
  const f = form(state,'新建论文核验',
    field('论文结论',`<textarea class="cmta" name="statement" rows="3" maxlength="1000" required placeholder="论文里的原话，或一句话概括"></textarea>`) +
    `<div class="two">${field('论文',input('paper','',200,'required list="kb-papers" placeholder="选择或填写论文名"') + '<datalist id="kb-papers"></datalist>')}${field('位置',input('anchor','',200,'placeholder="例如：表 2、第 4.3 节"'))}</div>`,
    async v => {
      const paper = must(v.paper);
      return 'claim:' + (await API.post('/v1/research/claims',{scope:state.scope,paper_kind:'library',paper_id:paper,statement:must(v.statement),anchor:v.anchor.trim()})).id;
    },'claim');
  API.get('/v1/papers').then(rows => { f.querySelector('datalist').innerHTML = rows.map(p => `<option value="${esc(p.title.slice(0,200))}">`).join('') }).catch(() => {});
}
function act(button,state,row) {
  const {kb,id,libraryCheck,libraryState,libraryChapter} = button.dataset;
  if (button.hasAttribute('data-library-study') || libraryChapter!==undefined) return void study(state,row,libraryChapter);
  if (libraryCheck || libraryState) return void save(state,row,libraryCheck || libraryState);
  if (kb==='draft') return void openDraft(state,id);
  if (kb==='keep' || kb==='drop') return void decideDraft(state,id,kb==='keep');
  if (kb==='undraft') { state.selected = null; return libraryPaint() }
  if (kb==='only') { only = id; return libraryPaint() }
  if (kb==='new') return void create(state,id);
  if (kb==='edit' && row) return row.type==='finding' ? findingForm(state,row) : row.type==='claim' ? claimForm(state,row) : docForm(state,row);
}
return {list,detail,act,canStudy};
}
