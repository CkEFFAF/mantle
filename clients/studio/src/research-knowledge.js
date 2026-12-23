/* R-13. Knowledge is a read-only projection of one project's documents.
 * Opening a document as a user never advances a Bot's read revision. */
let researchKnowledge = null;
const knowledgeCurrent = state => !!state && state===researchKnowledge && S.ws==='research' &&
  state.scope===liveResearchScope() && state.scope.startsWith('user:'+LIVE.uid+'/domain:research/project:');
const knowledgeStatus = new Map([['active','启用'],['paused','已暂停'],['degraded','受限']]);

function liveKnowledgeReset() { researchKnowledge = null }
function liveKnowledgeBind() {
  if (S.ws!=='research' || !liveResearchScope() || !document.querySelector('[data-live-knowledge]')) {
    liveKnowledgeReset();
  } else if (!knowledgeCurrent(researchKnowledge)) {
    void knowledgeLoad(liveResearchScope());
  }
}
function knowledgePaint(state) {
  if (knowledgeCurrent(state))
    for (const panel of document.querySelectorAll('[data-live-knowledge]')) panel.outerHTML = liveKnowledgePanel();
}

async function knowledgeNames(state) {
  // Only link entries also visible in the current project's document list.
  const entries = new Set([...state.docs.values()].map(doc=>doc.entry));
  const seen = new Set();
  const query = new URLSearchParams({scope_id:state.scope,limit:'1000'});
  while (entries.size && knowledgeCurrent(state)) {
    const page = await API.get('/v1/documents?'+query);
    if (!knowledgeCurrent(state)) return;
    for (const item of page.items) {
      if (item.scope_id!==state.scope || !entries.has(item.id) || typeof item.name!=='string') continue;
      state.names.set(item.id,item.name);
      entries.delete(item.id);
    }
    if (!researchId(page.next_cursor) || seen.has(page.next_cursor)) return;
    seen.add(page.next_cursor);
    query.set('cursor',page.next_cursor);
  }
}
function knowledgeReads(rows,docs) {
  const result = new Map();
  for (const row of rows) {
    const doc = docs.get(row.doc_id), read = row.revision_read;
    if (!doc || result.has(doc.id) || row.kind!==doc.group || row.code!==doc.code ||
        row.revision!==doc.revision || row.onboarding!==doc.onboarding ||
        (read!==null && (!Number.isSafeInteger(read) || read<1 || read>doc.revision)) ||
        row.stale!==(read===null || read<doc.revision)) throw new Error('revision');
    result.set(doc.id,read);
  }
  // A partial or mismatched response cannot establish that everything is current.
  if (result.size!==docs.size) throw new Error('incomplete');
  return result;
}
async function knowledgeLoad(scope) {
  const state = researchKnowledge = {scope,loading:true,bots:[],docs:new Map(),names:new Map()};
  if (!knowledgeCurrent(state)) return;
  knowledgePaint(state);
  try {
    const bots = await API.get('/v1/bots');
    if (!knowledgeCurrent(state)) return;
    const ids = new Set();
    for (const {id,name,status,projects} of bots) {
      if (!Array.isArray(projects) || !projects.includes(scope) || !researchId(id) ||
          !knowledgeStatus.has(status) || typeof name!=='string' || ids.has(id)) continue;
      ids.add(id);
      state.bots.push({id,name,status});
    }
    if (!ids.size) return;
    const query = '?scope='+encodeURIComponent(scope);
    const rows = await API.get('/v1/research/docs'+query);
    if (!knowledgeCurrent(state)) return;
    for (const raw of rows) {
      const doc = libraryRead('doc',raw,scope);
      if (state.docs.has(doc.id) || !Number.isSafeInteger(raw.revision) || raw.revision<1)
        throw new Error('document');
      state.docs.set(doc.id,{...doc,revision:raw.revision});
    }
    if (!state.docs.size) return;
    // Limit simultaneous lookups, and stop scheduling work on a project change.
    const queue = state.bots.values();
    async function loadBot() {
      for (const bot of queue) {
        if (!knowledgeCurrent(state)) return;
        try {
          const data = await API.get('/v1/research/bots/'+bot.id+'/knowledge'+query);
          if (!knowledgeCurrent(state)) return;
          bot.reads = knowledgeReads(data,state.docs);
        } catch { bot.reads = null }
      }
    }
    await Promise.all([knowledgeNames(state).catch(()=>state.names.clear()),
      ...Array.from({length:Math.min(ids.size,4)},loadBot)]);
  } catch { state.error = true }
  finally { state.loading = false; knowledgePaint(state) }
}

function knowledgeCard(state,bot,index) {
  const head = (LIVE.keyOf[bot.id] ? av(LIVE.keyOf[bot.id],1) : '<span class="av sm '+tone[index%tone.length]+'">'+LIVE.face(bot.slug)+'</span>')+
    '<b>'+esc(bot.name)+'</b><span class="small muted">'+knowledgeStatus.get(bot.status)+'</span>';
  if (!bot.reads) return '<div class="kcard2"><div class="kch">'+head+
    '</div><span class="small muted">无法核对阅读状态，请刷新。</span></div>';
  let stale = 0, unread = 0;
  const links = [...state.docs.values()].map(doc=>{
    const read = bot.reads.get(doc.id), changed = read!==null && read<doc.revision;
    if (changed) stale++;
    if (read===null) unread++;
    const label = read===null ? '未读 · 现为 r'+doc.revision :
      changed ? '读过 r'+read+' · 现为 r'+doc.revision : '已读 r'+read;
    const chip = state.names.has(doc.entry)
      ? libraryChip({...doc,title:state.names.get(doc.entry)})
      : '<span class="small muted">'+esc(doc.code)+' · 文档不可用</span>';
    return '<div class="lks">'+chip+'<span class="small '+(changed?'kstale':'muted')+'">'+label+'</span></div>';
  });
  const badges = [stale && '需要重读 '+stale+' 份',unread && '未读 '+unread+' 份'].filter(Boolean).join(' · ');
  return '<div class="kcard2"><div class="kch">'+head+'<span style="margin-left:auto" class="'+
    (badges?'small kstale':'rst ok')+'">'+(badges || '都是最新')+'</span></div>'+links.join('')+'</div>';
}
function liveKnowledgePanel() {
  const state = knowledgeCurrent(researchKnowledge) ? researchKnowledge : null;
  const message = !liveResearchScope() ? '请选择科研项目。' : !state || state.loading ? '正在读取项目文档与阅读状态…' :
    state.error ? '无法读取当前项目的知识，请刷新。' : !state.bots.length ? '当前项目尚未关联 Bot。' :
    !state.docs.size ? '当前项目尚无领域文档或实验手册。' : '';
  return '<div data-live-knowledge style="display:contents">'+
    '<div class="kch"><span class="small muted">阅读状态以 Bot 实际读过的文档版本为准。</span>'+
    '<button class="btn sm2" data-knowledge-refresh style="margin-left:auto" '+(!state || state.loading?'disabled':'')+'>'+
    ic('refresh',14)+'刷新</button></div>'+
    (message ? uiState(!liveResearchScope() ? 'pick' : !state || state.loading ? 'loading' : state.error ? 'error' : 'empty',
      message, {icon:'books', lines:4}) :
      state.bots.map((bot,index)=>knowledgeCard(state,bot,index)).join(''))+'</div>';
}

async function knowledgeOpen(state,key) {
  const doc = state.docs.get(key.slice(4));
  if (!doc || libraryKey(doc)!==key || !state.names.has(doc.entry) || state.opening) return;
  state.opening = true;
  try {
    if (!libraryCurrent(researchLibrary) || researchLibrary.error) {
      const fetchRows = libraryFetch(state.scope,key);
      const target = researchLibrary;
      await fetchRows;
      if (!knowledgeCurrent(state) || !libraryCurrent(target) || target.selected!==key) {
        if (knowledgeCurrent(state)) toast('无法打开这份文档，请刷新后重试');
        return;
      }
    }
    const library = researchLibrary, row = library.rows.get(key);
    if (library.loading || library.saving) return toast('研究库正在更新，请稍后重试');
    if (!row || row.entry!==doc.entry || row.code!==doc.code || row.group!==doc.group)
      return toast('研究库文档已变化，请刷新后重试');
    library.selected = key;
    library.notice = '';
    S.xq.kb = '';
    S.browse.kb = false;
    openPanel('kb');
    renderMain();
  } finally { state.opening = false }
}
document.addEventListener('click',event=>{
  const button = event.target.closest('[data-live-knowledge] button');
  const state = researchKnowledge;
  if (!button || button.disabled || !knowledgeCurrent(state) || state.loading) return;
  if (button.hasAttribute('data-knowledge-refresh')) void knowledgeLoad(state.scope);
  else if (button.dataset.libraryEntry) void knowledgeOpen(state,button.dataset.libraryEntry);
});
