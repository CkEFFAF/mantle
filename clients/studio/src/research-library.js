/* RS-3. A library and all pending reads belong to one visit to one project. */
let researchLibrary = null;
const libraryGroups = [
  ['domain','领域文档','books'], ['finding','发现档案','bulb'],
  ['claim','论文结论核验','check2'], ['manual','实验手册','manual'],
];
const libraryChecks = new Map([
  ['consistent','一致'], ['partial','部分一致'], ['inconsistent','不一致'], ['unverified','未验证'],
]);
const libraryKinds = new Map([['phenomenon','现象'],['result','结果'],['problem','问题'],['conclusion','结论']]);
const libraryStates = new Map([['open','待解决'],['verified','已验证'],['resolved','已解决'],['rejected','已驳回']]);
const libraryTypes = new Map([
  ['doc','文档'],['claim','论文核验'],['finding','发现档案'],['variant','变体'],['run','运行'],
  ['idea','想法'],['baseline','基线'],['snapshot','快照'],['board','看板'],['report','周报'],['queue_item','实验队列'],
]);
const libraryCurrent = s => !!s && researchLibrary === s && s.scope === liveResearchScope() &&
  s.scope.startsWith('user:' + LIVE.uid + '/domain:research/project:');
const libraryKey = row => row.type + ':' + row.id;
const libraryDoc = row => row.group === 'domain' || row.group === 'manual';

function liveLibraryReset() {
  if (researchLibrary?.rows.size && !researchLibrary.error) keepResearch(researchLibrary.scope,'library',researchLibrary);
  researchLibrary = null;
  S.xq.kb = '';
  S.browse.kb = false;
}

function libraryRead(type, row, scope) {
  if (!researchId(row.id) || row.scope_id !== scope || !Number.isSafeInteger(row.version) || row.version < 1 ||
      typeof row.code !== 'string') throw new Error('entry');
  const base = {id:row.id,type,group:type,code:row.code,version:row.version};
  if (type === 'doc' && ['manual','domain'].includes(row.kind) && researchId(row.entry_id))
    return {...base,group:row.kind,entry:row.entry_id,title:row.kind==='manual'?'实验手册':'领域文档',
      onboarding:row.bot_onboarding === true,summary:row.summary};
  if (type === 'finding' && libraryKinds.has(row.kind) && libraryStates.has(row.status))
    return {...base,title:row.title,text:row.body,kind:row.kind,status:row.status};
  if (type === 'claim' && libraryChecks.has(row.status) && typeof row.note === 'string')
    return {...base,title:row.statement,text:row.note,anchor:row.anchor,status:row.status};
  throw new Error('entry');
}

async function libraryFetch(scope, selected, manual, notice = '') {
  const prior = researchLibrary?.scope === scope && !researchLibrary.error && researchLibrary.rows.size ? researchLibrary : keptResearch(scope,'library');
  const state = researchLibrary = {scope,selected:selected || prior?.selected,manual,notice,rows:prior?.rows || new Map(),loading:true};
  if (!libraryCurrent(state)) return;
  const query = '?scope=' + encodeURIComponent(scope);
  libraryPaint();
  try {
    const results = await Promise.all(['docs','findings','claims'].map(path => API.get('/v1/research/' + path + query)));
    if (!libraryCurrent(state)) return;
    const entries = new Map();
    for (const [i,type] of ['doc','finding','claim'].entries()) {
      for (const raw of results[i]) {
        const row = libraryRead(type,raw,scope);
        if (entries.has(libraryKey(row))) throw new Error('duplicate');
        const known = state.rows.get(libraryKey(row));
        if (known?.entry && known.entry === row.entry) row.title = known.title;
        entries.set(libraryKey(row),row);
      }
    }
    state.rows = entries;
    if (results[0].length) void libraryNames(state);
    const first = entries.values().next().value;
    state.selected = entries.has(state.selected) ? state.selected : first ? libraryKey(first) : null;
    if (state.manual) libraryManual(state,state.manual);
  } catch (error) {
    if (!libraryCurrent(state)) return;
    if (state.rows.size && passing(error)) state.notice = '更新失败，显示的是上次读到的内容。';
    else { state.error = true; state.rows = new Map() }
  }
  state.loading = false;
  libraryPaint();
}

async function libraryNames(state) {
  try {
    const page = await API.get('/v1/documents?scope_id=' + encodeURIComponent(state.scope) + '&limit=1000');
    if (!libraryCurrent(state)) return;
    const names = new Map(page.items.filter(item => item.scope_id === state.scope).map(item => [item.id,item.name]));
    for (const row of state.rows.values()) if (libraryDoc(row) && names.has(row.entry)) row.title = names.get(row.entry);
    libraryPaint();
  } catch { /* Selected items are independently checked against current document metadata. */ }
}

function libraryManual(state,code) {
  state.manual = null;
  const row = [...state.rows.values()].find(r => r.group === 'manual' && r.code === code);
  if (row) { state.selected = libraryKey(row); state.notice = '' }
  else { state.selected = null; state.notice = '当前项目尚未登记手册 ' + code }
}

function liveResearchOpenManual(code) {
  if (!/^M-\d{2,4}$/.test(code) || !liveResearchScope()) return;
  const state = researchLibrary;
  S.xq.kb = ''; S.browse.kb = false;
  if (libraryCurrent(state) && !state.error) {
    if (state.loading) state.manual = code;
    else libraryManual(state,code);
  } else void libraryFetch(liveResearchScope(),null,code);
  openPanel('kb');
  renderMain();
}

// Snapshots contain UTF-8 Markdown or the server's restricted rich-text tree.
// Never interpret Markdown HTML, links, tags, or mark attributes in this view.
function libraryPlain(node,depth = 0) {
  if (depth > 64) throw new Error('depth');
  if (node.type === 'text' && typeof node.text === 'string') return node.text;
  if (['hard_break','horizontal_rule'].includes(node.type)) return '\n';
  if (!['doc','paragraph','heading','blockquote','code_block'].includes(node.type) || !Array.isArray(node.content))
    throw new Error('format');
  return node.content.map(child => libraryPlain(child,depth+1)).join('') + '\n';
}

async function researchDocumentText(doc,entry,current) {
    const max = 1024 * 1024;
    const url = '/v1/library/' + entry + '/content?version=' + doc.snapshot_version_id;
    const options = {credentials:'same-origin',redirect:'error'};
    let response = await fetch(url,{...options,headers:{Range:'bytes=0-' + max}});
    // Empty Markdown snapshots have no satisfiable byte range.
    if (response.status === 416 && doc.format === 'markdown' && current()) response = await fetch(url,options);
    if (!current()) throw new Error('stale');
    const size = Number(response.headers.get('Content-Length'));
    if (!response.ok || !Number.isSafeInteger(size) || size > max || !response.headers.has('Content-Length'))
      throw new Error('snapshot');
    const bytes = await response.arrayBuffer();
    if (bytes.byteLength !== size) throw new Error('snapshot');
    const text = new TextDecoder('utf-8',{fatal:true}).decode(bytes);
    if (!current()) throw new Error('stale');
    if (doc.format === 'markdown') return text;
    else {
      const json = JSON.parse(text);
      if (json.format !== 'mantle.richtext.v1' || json.body?.type !== 'doc') throw new Error('format');
      return libraryPlain(json.body);
    }
}

async function librarySnapshot(state,row) {
  try {
    const doc = await API.get('/v1/documents/' + row.entry);
    if (!libraryCurrent(state)) return;
    if (doc.id !== row.entry || doc.library_item_id !== row.entry || doc.scope_id !== state.scope ||
        !['markdown','richtext'].includes(doc.format) || !researchId(doc.snapshot_version_id))
      throw new Error('document');
    row.title = doc.name;
    row.verified = true;
    if (state.selected !== libraryKey(row)) { row.reading = false; return }
    row.text = await researchDocumentText(doc,row.entry,() => libraryCurrent(state));
    row.stale = doc.snapshot_seq !== doc.seq;
  } catch { row.unavailable = true }
  if (libraryCurrent(state)) libraryPaint();
}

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

async function libraryCheck(state,row,status) {
  if (!libraryCurrent(state) || state.saving || row?.type !== 'claim' ||
      !libraryChecks.has(status) || status === row.status) return;
  state.saving = true;
  state.notice = '';
  libraryPaint();
  try {
    const reply = await API.patch('/v1/research/claims/' + row.id,{version:row.version,status,note:row.text});
    if (!libraryCurrent(state)) return;
    const saved = libraryRead('claim',reply,state.scope);
    if (saved.id !== row.id || saved.version <= row.version || saved.status !== status) throw new Error('claim');
    state.rows.set(libraryKey(row),saved);
    state.saving = false;
    libraryPaint();
  } catch (error) {
    if (!libraryCurrent(state)) return;
    const message = error?.status === 409 ? '核验已被修改，请核对最新状态后重新选择。' :
      '无法确认核验结果，请核对最新状态。';
    await libraryFetch(state.scope,state.selected,null,message);
  }
}

function libraryBadge(row) {
  if (row.type === 'claim') {
    const label = libraryChecks.get(row.status);
    return `<span class="pill2 ${CST[label]}">${label}</span>`;
  }
  if (row.type === 'finding') return `<span class="pill2 ${row.status==='open'?'f-open':row.status==='rejected'?'bad2':'f-ok'}">${libraryKinds.get(row.kind)} · ${libraryStates.get(row.status)}</span>`;
  return row.onboarding ? '<span class="pill2 bot">bot 入门</span>' : '';
}

kbList = function () {
  const state = researchLibrary;
  if (!libraryCurrent(state) || state.loading || state.error) return '';
  const q = S.xq.kb.trim().toLowerCase();
  const rows = [...state.rows.values()].filter(row => [row.code,row.title,row.text,row.anchor,
    row.verified ? row.summary : '',libraryKinds.get(row.kind),libraryStates.get(row.status),libraryChecks.get(row.status)]
    .join(' ').toLowerCase().includes(q));
  return libraryGroups.map(([group,label,icon]) => {
    const items = rows.filter(row => row.group === group);
    if (!items.length) return '';
    return `<div class="kbh">${ic(icon,13)}${label}<span class="num">${items.length}</span></div>` + items.map(row =>
      `<button class="kbi${state.selected===libraryKey(row)?' on':''}" data-library-entry="${libraryKey(row)}">
       <span class="kbid">${hlq(row.code,q)}</span><span class="kbt">${hlq(row.title,q)}</span>${libraryBadge(row)}</button>`).join('');
  }).join('') || '<p class="small muted">没有匹配的内容。</p>';
};

function libraryChip(row) {
  const style = {claim:'claim',finding:'find',manual:'man',domain:'doc'}[row.group];
  return `<button class="lk lk-${style}" data-library-entry="${libraryKey(row)}"><span>${esc(row.code)}</span><span class="lsub">${esc(row.title)}</span></button>`;
}

// Private learning references are opt-in. Never merge them into the project
// backlink feed or carry the response into another selection.
function libraryCanQueryChapters(state,row) {
  return LIVE.on && S.ws==='research' && libraryCurrent(state) &&
    researchProjects.has(state.scope) && row && row===state.rows.get(state.selected) &&
    (row.group==='domain' || row.group==='finding');
}
function libraryChapterLinks(state,row) {
  if (!libraryCanQueryChapters(state,row)) return '';
  const q=state.study?.row===row?state.study:null;
  const links=q?.items?.map((c,i)=>{
    if (!learningRuntime.bookForChapter(c)) return '';
    const title=esc(`${c.book_title} · 第 ${c.chapter_idx+1} 章 ${c.chapter_title} · 材料修订 ${c.revision}`);
    return `<button class="lk lk-doc" data-library-chapter="${i}" title="${title}">${ic('book',13)}<span class="lsub">${title}</span></button>`;
  }).join('');
  const status=q?.error || (q?.items?.length && !links) ? '无法读取学习章节，请稍后重试。' :
    q?.items?.length===0 ? '暂无引用此材料的学习章节。' : q?.items?.length===50 ? '最多显示 50 条' : '';
  return `<div class="xblrow"><span class="small muted">我的学习</span><div class="lks">
    <button class="link small" data-library-study ${q?.busy?'disabled':''}>${q?.busy?'正在读取…':q?'重新查询':'查询引用章节'}</button>
    ${links||''}<span class="small muted" role="status">${status}</span></div></div>`;
}
async function libraryChapters(state,row,index) {
  if (!libraryCanQueryChapters(state,row) || state.study?.busy) return;
  const open=index!==undefined;
  const q=open?state.study:{row};
  if (!q || q.row!==row) return;
  const item=q.items?.[index], owner=LIVE.uid;
  state.study=q;
  q.busy=true;
  libraryPaint();
  const active=()=>state.study===q && LIVE.uid===owner && libraryCanQueryChapters(state,row);
  try {
    const runtime=await activateLearning();
    if (!active()) return;
    if (!runtime.canQueryChapters()) throw Error();
    await runtime.learningOwner(owner);
    if (!active()) return;
    if (open) {
      const book=item && runtime.bookForChapter(item);
      if (!book) throw Error();
      await runtime.openLiveBook(book,item.chapter_idx,item.chapter_id);
      return;
    }
    const items=await API.get(learningResearchPath+'chapters?project_id='+encodeURIComponent(state.scope)+
      '&kind='+row.type+'&key='+row.id);
    if (!active()) return;
    await runtime.learningOwner(owner);
    if (!active()) return;
    if (!Array.isArray(items) || items.length>50 || !items.every(c=>researchId(c?.book_id) &&
        researchId(c.chapter_id) && researchId(c.source_id) && researchRevision(c.revision) &&
        Number.isSafeInteger(c.chapter_idx) && c.chapter_idx>=0 &&
        typeof c.book_title==='string' && typeof c.chapter_title==='string')) throw Error();
    q.items=items;
  } catch { q.items=[]; q.error=true }
  finally {
    q.busy=false;
    if (active()) libraryPaint();
  }
}

function libraryLinks(state,row) {
  const grouped = new Map();
  for (const item of row.links || []) {
    let label = libraryTypes.get(item.kind), html;
    if (item.kind === 'variant') {
      const v = liveResearchVariant(item.id);
      if (!v) continue;
      html = `<button class="lk lk-var" data-library-variant="${item.id}"><span class="lsub">${esc(v.idea + '/' + v.slug)}</span></button>`;
    } else if (['doc','finding','claim'].includes(item.kind)) {
      const target = state.rows.get(item.kind + ':' + item.id);
      if (!target) continue;
      html = libraryChip(target);
    } else html = `<span class="lk"><span class="lsub">${esc(item.code || item.title || item.id.slice(0,8))}</span></span>`;
    if (!grouped.has(label)) grouped.set(label,new Set());
    grouped.get(label).add(html);
  }
  const links = [...grouped].map(([label,items]) =>
    `<div class="xblrow"><span class="small muted">${label}</span><div class="lks">${[...items].join('')}</div></div>`).join('');
  const codes = new Set([...((row.text || '').matchAll(/\[\[\s*([DFMC]-\d{1,4})\s*\]\]/g))].map(match => match[1]));
  const mentions = [...state.rows.values()].filter(r => r !== row && codes.has(r.code));
  const message = row.links === false ? '反向链接读取失败，请刷新重试。' : !row.links ? '正在读取…' : '暂无项目内的反向链接。';
  return (mentions.length ? `<section><h3>文内提及</h3><div class="lks">${mentions.map(libraryChip).join('')}</div></section>` : '') +
    `<section class="xbl"><h4>${ic('backlink',14)}反向链接</h4>${links || (!row.links && row.links !== false ? uiState('loading','正在读取反向链接…',{compact:true}) : `<p class="small muted">${message}</p>`)}${libraryChapterLinks(state,row)}</section>`;
}

function libraryDetail(state) {
  const row = state?.rows.get(state.selected);
  const refresh = `<button class="btn sm2" data-library-refresh ${state?.loading||state?.saving?'disabled':''}>${ic('refresh',14)}刷新</button>`;
  const notice = state?.notice ? `<div class="xcta" role="alert">${esc(state.notice)}</div>` : '';
  if (!row) {
    const view = !liveResearchScope() ? uiState('pick','请选择科研项目',{icon:'flask'}) :
      !state || state.loading && !state.rows.size ? uiState('loading','正在读取研究库…',{lines:5}) :
      state.error ? uiState('error','研究库读取失败，请刷新重试。') :
      state.rows.size ? uiState('pick','请从列表选择条目。',{icon:'books',hint:'左侧「浏览」按领域文档、发现档案、论文结论核验、实验手册分组。'}) :
      uiState('empty','当前项目尚无研究资料。',{icon:'books',hint:'研究伙伴读论文、整理实验后会在这里写领域文档与发现；也可以在群聊里让它起草一份领域文档。'});
    return `<div class="xdoc"><div class="xhead"><h2>研究库</h2>${refresh}</div>${notice}${view}</div>`;
  }
  const group = libraryGroups.find(([key]) => key === row.group)[1];
  const document = libraryDoc(row);
  const body = !document ? row.text : row.unavailable ? '无法读取已保存的文档快照。' : row.text ?? '正在读取快照…';
  return `<div class="xdoc" style="overflow-wrap:anywhere"><div class="xcrumb small muted">研究库 / ${group} / ${esc(row.code)}</div>
    <div class="xhead"><h2>${esc(row.title)}</h2>${libraryBadge(row)}<span class="xhact">
    ${row.group==='manual' && row.code==='M-04' ? '<button class="btn sm2" data-open-rules="stop">止损规则</button><button class="btn sm2" data-open-rules="auto">自动处理</button>' : ''}${refresh}</span></div>${notice}
    ${document && row.verified ? `<div class="small muted">${row.stale?'已保存快照 · 有更新尚未生成快照':'已保存快照'}${row.summary?' · '+esc(row.summary):''}</div>` : ''}
    ${row.anchor?`<p class="small muted">论文位置 · ${esc(row.anchor)}</p>`:''}
    <div class="xbody" style="white-space:pre-wrap">${esc(body || (document?'空白文档':'暂无说明'))}</div>
    ${row.type==='claim'?`<div class="seg2" role="group" aria-label="核验状态">${[...libraryChecks].map(([key,label]) =>
      `<button aria-pressed="${key===row.status}" data-library-check="${key}" ${state.saving?'disabled':''}>${label}</button>`).join('')}</div>`:''}
    ${libraryLinks(state,row)}</div>`;
}

function liveLibraryPanel() {
  const state = libraryCurrent(researchLibrary) ? researchLibrary : null;
  return browseShell('kb',kbList(),libraryDetail(state),'搜领域文档、发现、手册、核验')
    .replace('class="xcq"','class="xcq" data-live-library');
}

function libraryPaint() {
  for (const panel of document.querySelectorAll('[data-live-library]')) {
    panel.querySelector('[data-list=kb]').innerHTML = kbList();
    panel.querySelector('.xmain').innerHTML = libraryDetail(libraryCurrent(researchLibrary) ? researchLibrary : null);
  }
  liveLibraryBind();
}

function liveLibraryBind() {
  const state = researchLibrary, hosts = document.querySelectorAll('[data-live-library]');
  if (state?.study && (!hosts.length || !libraryCanQueryChapters(state,state.study.row))) state.study=null;
  if (!hosts.length || !liveResearchScope()) return;
  if (!libraryCurrent(state)) {
    if (liveResearchScope().startsWith('user:' + LIVE.uid + '/domain:research/project:')) void libraryFetch(liveResearchScope());
    return;
  }
  if (state.loading) return;
  const row = state.rows.get(state.selected);
  if (row && row.links === undefined) void libraryBacklinks(state,row);
  if (row && libraryDoc(row) && !row.reading) { row.reading = true; void librarySnapshot(state,row) }
  for (const panel of hosts) panel.onclick = event => {
    const button = event.target.closest('button');
    if (!button || button.disabled || !libraryCurrent(state)) return;
    const {libraryRefresh,libraryCheck:status,libraryEntry,libraryVariant} = button.dataset;
    if (button.hasAttribute('data-library-study') || button.hasAttribute('data-library-chapter'))
      return void libraryChapters(state,row,button.dataset.libraryChapter);
    if (libraryRefresh !== undefined) return void libraryFetch(state.scope,state.selected);
    if (status) return void libraryCheck(state,row,status);
    if (libraryVariant && liveResearchVariant(libraryVariant)) return liveResearchOpenVariant(libraryVariant);
    if (!state.rows.has(libraryEntry)) return;
    state.selected = libraryEntry;
    state.notice = '';
    S.browse.kb = false;
    renderMain();
  };
}
