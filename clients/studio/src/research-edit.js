/* RS-5-2, RS-5-3. Ideas and variants are written here, as well as by Bots through the SDK. Every save
 * carries the version on screen. A form belongs to the project it was opened in. */
const sourceKinds = {paper:'论文',finding:'发现',doc:'文档',idea:'想法'};
const ideaDetailPath = id => '/v1/research/ideas/' + id;
const sourceKey = (kind,id) => kind + ':' + id;
/* Names for source chips. A list that cannot be read leaves its rows out instead of failing the form. */
async function sourceChoices(state) {
  if (state.choices) return state.choices;
  const query = encodeURIComponent(state.scope), rows = new Map();
  const put = (kind,id,label) => { if (researchId(id)) rows.set(sourceKey(kind,id),{kind,id,label}) };
  const read = path => API.get(path).then(r => Array.isArray(r) ? r : []).catch(() => { rows.partial = true; return [] });
  const [papers,findings,docs] = await Promise.all([read('/v1/papers'),read('/v1/research/findings?scope='+query),read('/v1/research/docs?scope='+query)]);
  for (const p of papers) if (!p.scope_id || p.scope_id===state.scope) put('paper',p.id,p.title);
  for (const f of findings) if (f.scope_id===state.scope) put('finding',f.id,f.code+' '+f.title);
  for (const d of docs) if (d.scope_id===state.scope) put('doc',d.id,d.code+' '+(d.summary || (d.kind==='manual'?'实验手册':'领域文档')));
  if (!rows.partial) state.choices = rows;
  return rows;
}
function ideaSourceLabel(state,link) {
  const known = link.dst_kind==='idea' ? state.ideas.get(link.dst_id)?.title : state.names?.get(sourceKey(link.dst_kind,link.dst_id))?.label;
  return known || (sourceKinds[link.dst_kind] || '记录') + ' ' + String(link.dst_id || link.dst_key || '').slice(0,8);
}
function ideaSourcesHtml(state,idea) {
  const links = state.sources?.get(idea.id);
  if (!links?.rows?.length) return '';
  return '<span class="small muted">来源</span>' + links.rows.map(l => {
    const name = `${sourceKinds[l.dst_kind] || '记录'} · ${esc(ideaSourceLabel(state,l).slice(0,80))}`;
    return l.dst_kind==='paper' && researchId(l.dst_id) ? `<button class="srcchip" data-paper-open="${l.dst_id}">${name}</button>` : `<span class="srcchip">${name}</span>`;
  }).join('');
}
function ideaSourcesPaint(state) {
  if (state!==researchCurrent) return;
  for (const el of document.querySelectorAll('[data-idea-sources]')) {
    const idea = state.ideas.get(el.dataset.ideaSources);
    if (idea) el.innerHTML = ideaSourcesHtml(state,idea);
  }
}
async function ideaSourcesLoad(state,idea,fresh=false) {
  state.sources ||= new Map();
  const seen = state.sources.get(idea.id);
  if (!fresh && seen && (seen.pending || seen.version===idea.version)) return seen.pending || seen;
  const entry = {version:idea.version,rows:seen?.rows || null};
  entry.pending = (async () => {
    try {
      const got = await API.get(ideaDetailPath(idea.id));
      if (got.id!==idea.id || got.scope_id!==state.scope || !Array.isArray(got.outgoing)) throw new Error('idea');
      entry.rows = got.outgoing.filter(l => l.rel==='source' && l.src_id===idea.id && researchId(l.id));
      if (entry.rows.some(l => l.dst_kind!=='idea')) state.names = await sourceChoices(state);
    } catch { entry.failed = true }
    entry.pending = null;
    ideaSourcesPaint(state);
    return entry;
  })();
  state.sources.set(idea.id,entry);
  return entry.pending;
}
function ideaSourcesBind() {
  const state = researchCurrent;
  if (!LIVE.on || !state) return;
  for (const el of document.querySelectorAll('[data-idea-sources]')) {
    const idea = state.ideas.get(el.dataset.ideaSources);
    if (idea) void ideaSourcesLoad(state,idea);
  }
}

const slugFrom = text => text.toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,48).replace(/-+$/,'');
function researchDialog(title,body,submit) {
  const state = researchCurrent, el = document.createElement('dialog');
  el.className = 'rdlg'; el.setAttribute('aria-label',title);
  el.innerHTML = `<form><header><h2>${esc(title)}</h2><button class="iconbtn sm" type="button" data-close aria-label="关闭">${ic('x',15)}</button></header>
    ${body}<p class="small" role="alert" data-error></p><footer><button type="button" class="btn sm2" data-close>取消</button><button class="btn primary sm2" type="submit">保存</button></footer></form>`;
  document.body.append(el);
  const form = el.querySelector('form'), fail = text => { el.querySelector('[data-error]').textContent = text };
  let busy = false;
  const lock = on => { busy = on; form.querySelector('[type=submit]').disabled = on; form.querySelector('[type=submit]').textContent = on?'正在保存…':'保存' };
  el.querySelectorAll('[data-close]').forEach(b => { b.onclick = () => { if (!busy) el.close() } });
  el.oncancel = e => { if (busy) e.preventDefault() };
  el.onclose = () => el.remove();
  form.onsubmit = async e => {
    e.preventDefault();
    if (busy) return;
    if (state!==researchCurrent) { fail('项目已切换，请关闭后重新打开。'); return }
    lock(true); fail('');
    try {
      const done = await submit(form.elements,state);
      if (done===false) return;
      el.close();
      if (state!==researchCurrent) return;
      if (done?.idea) state.selected = done.idea;
      if (done?.variant) state.variant = done.variant;
      state.sources?.clear();
      await researchLoadArchive(state);
      if (done?.notice) toast(done.notice);
    } catch (error) {
      fail(error.status===409 ? (error.taken?'这个短名已被占用，请换一个。':'内容在别处改过了。请复制你的改动，关闭后重新打开再改。') :
        error.status===422 ? '请检查短名、长度和选项。' : error.status===403 ? '当前账号没有写入权限。' : '没有确认保存，请刷新核对后再试。');
    } finally { lock(false) }
  };
  el.showModal();
  return {el,form,fail};
}
const rfield = (label,control,hint='') => `<label>${label}${control}${hint?`<span class="small muted">${hint}</span>`:''}</label>`;
const rinput = (name,value,max,extra='') => `<input class="field" name="${name}" maxlength="${max}" value="${esc(value)}" ${extra}>`;
const rarea = (name,value,max,rows=3) => `<textarea class="cmta" name="${name}" maxlength="${max}" rows="${rows}">${esc(value)}</textarea>`;
const rselect = (name,rows,value) => `<select class="field" name="${name}">${rows.map(([k,l]) => `<option value="${esc(k)}" ${k===value?'selected':''}>${esc(l)}</option>`).join('')}</select>`;
const slugField = (hint,dot='') => rfield('短名',rinput('slug','',48,'required pattern="[a-z0-9][a-z0-9'+dot+'\\-]*" autocapitalize="off" spellcheck="false"'),hint);
function suggestSlug(form) {
  let own = false;
  form.elements.slug.oninput = () => { own = true };
  form.elements.title.oninput = () => { if (!own) form.elements.slug.value = slugFrom(form.elements.title.value) };
}
const splitTags = text => [...new Set(text.split(/[,，、\n]/).map(t => t.trim()).filter(Boolean))].slice(0,16);
const taken = promise => promise.catch(error => { if (error.status===409) error.taken = true; throw error });

/* Chosen sources are a set beside the form. They are applied only when the form is saved. */
function sourcePicker(form,state,chosen,idea) {
  const box = form.querySelector('[data-source-box]'), select = form.elements.source;
  const label = item => (sourceKinds[item.kind] || '记录') + ' · ' + item.label;
  let rows = new Map();
  const paint = () => {
    box.innerHTML = [...chosen].map(([key,item]) => `<span class="srcchip">${esc(label(item).slice(0,80))}${item.fixed?'':` <button type="button" data-drop="${esc(key)}" aria-label="移除 ${esc(item.label)}">×</button>`}</span>`).join('') || '<span class="small muted">还没有来源</span>';
    const groups = Object.entries(sourceKinds).map(([kind,name]) => {
      const list = [...rows].filter(([key,item]) => item.kind===kind && !chosen.has(key));
      return list.length ? `<optgroup label="${name}">${list.map(([key,item]) => `<option value="${key}">${esc(item.label.slice(0,90))}</option>`).join('')}</optgroup>` : '';
    }).join('');
    select.innerHTML = `<option value="">${groups?'添加来源…':'没有可选的论文、发现或文档'}</option>${groups}`;
  };
  select.innerHTML = '<option value="">正在读取…</option>';
  select.onchange = () => { const item = rows.get(select.value); if (item) chosen.set(select.value,item); paint() };
  box.onclick = e => { const key = e.target.closest('[data-drop]')?.dataset.drop; if (key) { chosen.delete(key); paint() } };
  void sourceChoices(state).then(got => {
    rows = new Map(got);
    for (const i of state.ideas.values()) if (i.id!==idea) rows.set(sourceKey('idea',i.id),{kind:'idea',id:i.id,label:i.title});
    for (const [key,item] of chosen) item.label = rows.get(key)?.label || item.label;
    paint();
  });
}
const sourceField = '<div class="rsrc"><span>来源</span><div class="wrap" data-source-box></div><select class="field" name="source" aria-label="添加来源"></select></div>';
async function applySources(id,before,chosen) {
  const add = [...chosen].filter(([key]) => !before.has(key)).map(([,item]) =>
    API.post('/v1/research/links',{src_kind:'idea',src_id:id,dst_kind:item.kind,dst_id:item.id,rel:'source'}));
  const drop = [...before].filter(([key]) => !chosen.has(key)).map(([,item]) => API.req('DELETE','/v1/research/links/'+item.link));
  const results = await Promise.allSettled([...add,...drop]);
  return results.every(r => r.status==='fulfilled');
}
function ideaCreate() {
  const chosen = new Map(), state = researchCurrent;
  const {form} = researchDialog('新建想法',`${rfield('标题',rinput('title','',120,'required'))}
    ${slugField('小写字母、数字和连字符，用来在对话里引用，例如 edge-aware')}
    ${rfield('最初想法',rarea('origin','',8000,5),'为什么想做、打算怎么验证')}
    ${rfield('标签',rinput('tags','',300),'用逗号分开')}${sourceField}`,async (f,state) => {
    const saved = await taken(API.post('/v1/research/ideas',{scope:state.scope,slug:f.slug.value.trim(),title:f.title.value.trim(),origin:f.origin.value.trim(),tags:splitTags(f.tags.value)}));
    const whole = await applySources(saved.id,new Map(),chosen);
    return {idea:saved.id,notice:whole?'已新建想法':'想法已新建，但有来源没有保存，请在「编辑」里补上'};
  });
  suggestSlug(form);
  sourcePicker(form,state,chosen,null);
}
async function ideaEdit(state,idea) {
  const links = await ideaSourcesLoad(state,idea,true);
  if (state!==researchCurrent) return;
  if (links.failed) { toast('读不到这个想法的当前内容，请重试'); return }
  const before = new Map(links.rows.filter(l => l.dst_id).map(l => [sourceKey(l.dst_kind,l.dst_id),{kind:l.dst_kind,id:l.dst_id,label:ideaSourceLabel(state,l),link:l.id,fixed:l.origin!=='manual'}]));
  const chosen = new Map(before);
  const base = {title:idea.title,origin:idea.origin,status:idea.status,tags:idea.tags.join('，'),conclusion:idea.conclusion};
  const {form} = researchDialog('编辑想法',`${rfield('标题',rinput('title',base.title,120,'required'))}
    ${rfield('状态',rselect('status',['idea','active','concluded','abandoned'].map(k => [k,researchLabels[k]]),base.status))}
    ${rfield('最初想法',rarea('origin',base.origin,8000,4))}${rfield('结论与下一步',rarea('conclusion',base.conclusion,8000,4))}
    ${rfield('标签',rinput('tags',base.tags,300),'用逗号分开')}${sourceField}`,async (f) => {
    const changes = {};
    for (const key of ['title','origin','conclusion']) if (f[key].value!==base[key]) changes[key] = f[key].value.trim();
    if (f.status.value!==base.status) changes.status = f.status.value;
    if (f.tags.value!==base.tags) changes.tags = splitTags(f.tags.value);
    if (Object.keys(changes).length) await API.patch(ideaDetailPath(idea.id),{version:idea.version,...changes});
    const whole = await applySources(idea.id,before,chosen);
    return {idea:idea.id,notice:whole?'已保存':'文字已保存，但有来源没有更新，请重新打开核对'};
  });
  sourcePicker(form,state,chosen,idea.id);
}
/* What a change was made on: any variant of the project, found by typing. Scores count from it. */
function startField(state,idea,v,parent) {
  return `<div class="startpick"><span>起点</span><input type="hidden" name="parent" value="${parent?.id || ''}"><div data-start-now></div>
    <input class="field" type="search" data-start-q placeholder="找变体：短名、标题或想法" aria-label="找起点" autocomplete="off"><div data-start-list role="listbox" aria-label="可选的起点"></div>
    <span class="small muted">这次改动是在哪一版上做的，可以是别的想法里的变体。综合分只算比它多出来的</span></div>`;
}
function startBind(form,state,idea,v) {
  const box = form.querySelector('.startpick'), hidden = form.elements.parent, q = box.querySelector('[data-start-q]'), below = new Set(v ? [v.id] : []);
  // Whatever was made on this variant cannot be what it was made on.
  for (let grew = !!v; grew;) { grew = false; for (const x of state.variants.values()) if (below.has(x.parent_id) && !below.has(x.id)) { below.add(x.id); grew = true } }
  const all = [...state.variants.values()].filter(x => !below.has(x.id) && !researchSide(state.ideas.get(x.idea_id))).sort((a,b) => (b.idea_id===idea.id)-(a.idea_id===idea.id) || (a.id<b.id?1:-1));
  const row = x => `<b>${esc(x.slug)}</b><span>${esc(x.title)}</span><small class="muted">${esc(state.ideas.get(x.idea_id)?.title || '')}</small>`;
  const paint = () => {
    const now = state.variants.get(hidden.value), words = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    box.querySelector('[data-start-now]').innerHTML = now ? `<span class="srcchip">${esc(now.slug)} · ${esc(state.ideas.get(now.idea_id)?.title || '')} <button type="button" data-start="" aria-label="去掉起点">×</button></span>` : '<span class="small muted">没有起点，只和项目对照比</span>';
    const found = all.filter(x => x.id!==hidden.value && words.every(w => [state.ideas.get(x.idea_id)?.slug,state.ideas.get(x.idea_id)?.title,x.slug,x.title].join(' ').toLowerCase().includes(w)));
    box.querySelector('[data-start-list]').innerHTML = found.slice(0,30).map(x => `<button type="button" role="option" aria-selected="false" data-start="${x.id}">${row(x)}</button>`).join('') || '<p class="small muted">没有符合的变体</p>';
  };
  box.addEventListener('click',e => { const b = e.target.closest('[data-start]'); if (b) { hidden.value = b.dataset.start; q.value = ''; paint() } });
  q.oninput = paint;
  q.onkeydown = e => { if (e.key==='Enter') { e.preventDefault(); if (q.value.trim()) box.querySelector('[data-start-list] [data-start]')?.click() } };
  paint();
}
function variantCreate(state,idea,parent) {
  const {form} = researchDialog('新建变体',`${startField(state,idea,null,parent)}
    ${rfield('标题',rinput('title','',120,'required'))}${slugField('例如 v2 或 v1.1，在这个想法里不能重复','.')}
    ${rfield('改动',rarea('change_summary','',2000,3),'和起点相比改了什么，一次只改一处最好比较')}`,async f => {
    const saved = await taken(API.post('/v1/research/variants',{idea_id:idea.id,slug:f.slug.value.trim(),title:f.title.value.trim(),parent_id:f.parent.value || null,change_summary:f.change_summary.value.trim()}));
    return {idea:idea.id,variant:saved.id,notice:'已新建变体'};
  });
  startBind(form,state,idea,null);
  suggestSlug(form);
}
function variantEdit(state,idea,v,start) {
  // Queued and running are written by the queue; they can be kept but not chosen.
  const states = ['idea','ready','done','abandoned'];
  if (!states.includes(v.status)) states.unshift(v.status);
  const {form} = researchDialog(start?'这次改动的起点':'编辑变体',start ? startField(state,idea,v,state.variants.get(v.parent_id)) : `${rfield('标题',rinput('title',v.title,120,'required'))}
    ${rfield('状态',rselect('status',states.map(k => [k,researchLabels[k] || '未知']),v.status))}
    ${rfield('改动',rarea('change_summary',v.change_summary,2000,3))}${rfield('结果',rarea('result_summary',v.result_summary,4000,3))}`,async f => {
    const changes = {};
    if (start) {
      if (f.parent.value!==(v.parent_id || '')) await API.patch('/v1/research/variants/'+v.id,{version:v.version,...(f.parent.value?{parent_id:f.parent.value}:{clear_parent:true})});
      return {idea:idea.id,variant:v.id,notice:'已保存，综合分按新的起点算'};
    }
    for (const key of ['title','change_summary','result_summary']) if (f[key].value!==v[key]) changes[key] = f[key].value.trim();
    if (f.status.value!==v.status) changes.status = f.status.value;
    if (Object.keys(changes).length) await API.patch('/v1/research/variants/'+v.id,{version:v.version,...changes});
    return {idea:idea.id,variant:v.id,notice:'已保存'};
  });
  if (start) { startBind(form,state,idea,v); form.querySelector('[data-start-q]').focus() }
}
const researchEditButton = (op,label,icon='pen') => `<button class="btn sm2" data-research-edit="${op}">${ic(icon,14)}${label}</button>`;
document.addEventListener('click',event => {
  const button = event.target.closest('[data-research-edit]'), state = researchCurrent;
  if (!button || !LIVE.on || !state || state.loading) return;
  const op = button.dataset.researchEdit, idea = state.ideas.get(state.selected), v = state.variants.get(state.variant);
  if (op==='idea-new') ideaCreate();
  else if (!idea) return;
  else if (op==='idea') void ideaEdit(state,idea);
  else if (op==='variant-new') variantCreate(state,idea,v);
  else if (op==='variant' && v) variantEdit(state,idea,v);
  else if (op==='variant-start' && v) variantEdit(state,idea,v,true);
});
