/* RS-3. A library and all pending reads belong to one visit to one project. */
let researchLibrary = null;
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
      onboarding:row.bot_onboarding === true,summary:row.summary || ''};
  if (type === 'finding' && libraryKinds.has(row.kind) && libraryStates.has(row.status))
    return {...base,title:row.title,text:row.body,kind:row.kind,status:row.status};
  if (type === 'claim' && libraryChecks.has(row.status) && typeof row.note === 'string')
    return {...base,title:row.statement,text:row.note,anchor:row.anchor,status:row.status,paper:row.paper_kind==='library' && !researchId(row.paper_id) ? row.paper_id : ''};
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
    Object.assign(row,{format:doc.format,seq:doc.seq});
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

const libraryTitle = row => libraryDoc(row) ? row.title.replace(/\.md$/i,'') : row.title;
function libraryChip(row) {
  const style = {claim:'claim',finding:'find',manual:'man',domain:'doc'}[row.group];
  return `<button type="button" class="lk lk-${style}" data-library-entry="${libraryKey(row)}"><span>${esc(row.code)}</span><span class="lsub">${esc(libraryTitle(row))}</span></button>`;
}

/* The list, the reader and the forms load with the first library panel (library-view.js). */
let libraryView = null, libraryWait = null, libraryFailed = false;
function libraryLoad() {
  libraryWait ??= import('/studio/library-view.js?v=__KB_TAG__').then(m => m.mountLibrary({API,LIVE,S,av,draftWindow:openDraftWindow,libraryChip,libraryTitle,esc,ic,hlq,uiState,toast,
    researchId,researchRevision,liveResearchScope,liveResearchVariant,researchProjects,activateLearning,
    library:() => researchLibrary,learning:() => learningRuntime,chaptersPath:learningResearchPath + 'chapters?project_id=',
    libraryKinds,libraryStates,libraryChecks,libraryTypes,libraryCurrent,libraryKey,libraryDoc,libraryRead,libraryFetch,libraryPaint,stepUp:() => stepUp(),variants:() => researchCurrent?.scope===liveResearchScope() ? researchCurrent : null}))
    .then(view => { libraryView = view; libraryFailed = false }, () => { libraryWait = null; libraryFailed = true }).then(libraryPaint);
}
// A chat opens a draft in a window of its own; the reader comes with the library.
async function openDraftWindow(scope,id,what) {
  if (!libraryView) { libraryLoad(); await libraryWait }
  const windows = await import('/studio/desk-windows.js?v=__WINDOWS_TAG__');
  if (!libraryView) throw Error();
  await libraryView.draftWindow(scope,id,what,windows.movable);
}
kbList = () => libraryView && libraryCurrent(researchLibrary) ? libraryView.list(researchLibrary) : '';
const libraryDetail = state => libraryView ? libraryView.detail(state) : `<div class="xdoc">${libraryFailed ?
  uiState('error','研究库没有加载出来',{action:'<button class="btn sm2" data-library-reload>重试</button>'}) :
  uiState('loading','正在读取研究库…',{lines:5})}</div>`;
const libraryBare = state => !!state && !state.rows.size && !state.loading;

function liveLibraryPanel() {
  const state = libraryCurrent(researchLibrary) ? researchLibrary : null;
  return browseShell('kb',kbList(),libraryDetail(state),'搜领域文档、发现、手册、核验')
    .replace('class="xcq"',`class="xcq kbp${libraryBare(state)?' kbare':''}" data-live-library`);
}

function libraryPaint() {
  for (const panel of document.querySelectorAll('[data-live-library]')) {
    panel.classList.toggle('kbare',libraryCurrent(researchLibrary) && libraryBare(researchLibrary));
    panel.querySelector('[data-list=kb]').innerHTML = kbList();
    panel.querySelector('.xmain').innerHTML = libraryDetail(libraryCurrent(researchLibrary) ? researchLibrary : null);
  }
  liveLibraryBind();
}

function liveLibraryBind() {
  const state = researchLibrary, hosts = document.querySelectorAll('[data-live-library]');
  if (state?.study && (!hosts.length || !libraryView?.canStudy(state,state.study.row))) state.study=null;
  if (!hosts.length) return;
  if (!libraryView && !libraryFailed) libraryLoad();
  for (const panel of hosts) panel.onclick = libraryClick;
  if (!liveResearchScope()) return;
  if (!libraryCurrent(state)) {
    if (liveResearchScope().startsWith('user:' + LIVE.uid + '/domain:research/project:')) void libraryFetch(liveResearchScope());
    return;
  }
  if (state.loading) return;
  const row = state.rows.get(state.selected);
  if (row && row.links === undefined) void libraryBacklinks(state,row);
  if (row && libraryDoc(row) && !row.reading) { row.reading = true; void librarySnapshot(state,row) }
}

function libraryClick(event) {
  const button = event.target.closest('button'), state = researchLibrary;
  if (!button || button.disabled) return;
  const {libraryEntry,libraryVariant} = button.dataset;
  if (button.hasAttribute('data-library-reload')) { libraryFailed = false; libraryPaint(); return }
  if (!libraryCurrent(state) || state.loading) return;
  if (button.hasAttribute('data-library-refresh')) return void libraryFetch(state.scope,state.selected);
  if (libraryVariant && liveResearchVariant(libraryVariant)) return liveResearchOpenVariant(libraryVariant);
  if (!state.rows.has(libraryEntry)) return void libraryView?.act(button,state,state.rows.get(state.selected));
  state.selected = libraryEntry;
  state.notice = '';
  S.browse.kb = false;
  renderMain();
}
