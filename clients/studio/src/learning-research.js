/* L-15. Import one pinned research revision into the chosen private space.
 * Research metadata never becomes a document body or a Bot task in Studio. */
const researchRef=m=>researchId(m?.key) && ['doc','finding'].includes(m.kind) && researchRevision(m.revision);
const sourceProject=(id,owner)=>typeof id==='string' && id.startsWith('user:'+owner+'/domain:research/project:');
const researchLabel=m=>m.kind==='finding'?'发现':m.onboarding?'Bot 入门文档':'领域文档';

// Deliberately read the learner's pinned copy, not the current project file.
function addResearchSnapshot(r,anchor,pop,id) {
  const link=document.createElement('button');
  link.className='link small';link.dataset.readerResearch='';
  link.textContent='查看导入时的研究资料';
  const text=document.createElement('div');
  text.dataset.researchText=''; text.className='small';
  text.style.cssText='max-height:30vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere';
  pop.style.maxWidth='calc(100vw - 24px)';
  pop.append(link,text);
  const active=()=>pop.isConnected && anchor.isConnected && LIVE.on && S.ws==='learning' &&
    activeReader(r) && r.book.space_id===S.lc;
  link.addEventListener('click',async ()=>{
    if (!active() || link.disabled) return;
    link.disabled=true;
    try {
      await learningOwner(r.owner);
      if (!active()) return;
      const source=await API.get('/v1/learning/sources/'+id);
      await learningOwner(r.owner);
      if (!active()) return;
      if (source.id!==id || source.space_id!==r.book.space_id || source.status!=='ready' ||
          source.kind!=='research' || typeof source.text!=='string') throw Error();
      text.textContent=source.text;
      text.tabIndex=0;
      link.remove();
      const box=pop.getBoundingClientRect();
      if (box.bottom>innerHeight-10) pop.style.top=Math.max(8,innerHeight-box.height-10)+'px';
      text.focus({preventScroll:true});
    } catch {
      if (active()) { text.textContent='暂时无法读取这份资料。'; link.disabled=false }
    }
  });
}

// A web page an agent read (0020). The server never opened it, so it is not shown as checked.
function webSource(s) {
  let u; try { u=new URL(s.url) } catch { return '' }
  return s.kind==='web' && /^https?:$/.test(u.protocol) ? `<small class="muted"><a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(u.host)}</a> · Agent 摘录，未核对</small>` : '';
}
let materialListId=0;
function learningMaterials(space,sources,css='nwsrc') {
  const id=++materialListId, owner=LIVE.uid;
  const labels=sources.map(s=>`<li>${css==='nwsrc'?ic('book',15):''}<div style="min-width:0;overflow-wrap:anywhere">
    <b>${esc(s.title)}</b>${s.kind==='research'?'<small class="muted" data-origin>正在核对研究库来源…</small>':webSource(s)}</div></li>`);
  if (sources.some(s=>s.kind==='research')) queueMicrotask(()=>void materialOrigins(id,space,sources,owner));
  return `<ul class="${css}" data-materials="${id}">${labels.join('')||'<li class="muted small">当前学习空间暂无资料</li>'}</ul>`;
}
async function materialOrigins(id,space,sources,owner) {
  const list=document.querySelector('[data-materials="'+id+'"]');
  const active=()=>list?.isConnected && LIVE.on && owner===LIVE.uid && S.ws==='learning' && space===S.lc && realCourse();
  if (!active()) return;
  const states=new Map();
  try {
    await learningOwner(owner);
    if (!active()) return;
    const rows=await API.get(learningResearchPath+'origins?space_id='+encodeURIComponent(space));
    if (!active()) return;
    await learningOwner(owner);
    if (!Array.isArray(rows) || rows.length>200) throw Error();
    for (const r of rows) {
      if (!researchRef(r) || !researchId(r.source_id) || !sourceProject(r.project_id,owner) ||
          states.has(r.source_id) || typeof r.updated!=='boolean' ||
          (r.current_revision!==null && !researchRevision(r.current_revision))) throw Error();
      const from=`研究库 · ${researchLabel(r)} · 修订 ${r.revision}`;
      states.set(r.source_id,from+(r.current_revision===null?' · 来源不可用，已保留原材料':
        r.updated || r.current_revision!==r.revision?' · 材料已更新，仍使用原版本':''));
    }
  } catch { states.clear() }
  if (!active()) return;
  sources.forEach((s,i)=>{
    const el=list.children[i]?.querySelector('[data-origin]');
    if (el) el.textContent=states.get(s.id)||'研究库 · 暂时无法核对来源，请重新打开';
  });
}

// The text is read here and shown for review. Nothing is uploaded until it is submitted.
async function importFile(form,file,status) {
  if (!file) return;
  if (!/\.(md|markdown|txt)$/i.test(file.name)) { status.textContent='只能读取 Markdown 或纯文本文件'; return }
  if (file.size>800000) { status.textContent='文件太大，请拆成几份'; return }
  let text;
  try { text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()).trim() }
  catch { status.textContent='读不出文字，请另存为 UTF-8 后再试'; return }
  if (imp!==form || form.src!=='file') return;
  if (!text || text.includes('\0') || [...text].length>200000) { status.textContent=text?'内容超过 200,000 字，请拆成几份':'文件里没有文字'; return }
  Object.assign(form,{src:'paste',paste:text,name:file.name.replace(/\.[^.]+$/,'').slice(0,200)});
  // The paste box is not on screen, so the wrapper keeps the text set above.
  impModal();
}
const prototypeImport=impModal;
impModal=function() {
  if (!LIVE.on || !imp) return prototypeImport();
  if (S.ws!=='learning' || !LEARN.on) {
    imp=null; prototypeImport(); toast('请先打开学习工作面'); return;
  }
  // Pasted text goes straight to step 3. Back must never show a demo extraction.
  if (imp.step===2) imp.step=1;
  if (!imp.owner) { imp.owner=LIVE.uid; imp.space=S.lc; imp.name='' }
  else if (imp.owner!==LIVE.uid || imp.space!==S.lc) { imp=null; prototypeImport(); return }
  else imp.paste=document.getElementById('impTa')?.value??imp.paste;
  prototypeImport();
  if (imp.step!==1) return;
  const box=document.querySelector('#limp .lmbox');
  for (const btn of box.querySelectorAll('[data-act="impSrc"]')) {
    if (!['paste','file','research'].includes(btn.dataset.s)) { btn.disabled=true; btn.title='请改用粘贴或文件' }
    if (btn.dataset.s==='research' && !realCourse()) { btn.disabled=true; btn.title='请先创建学习空间' }
  }
  if (imp.src==='file') {
    const drop=box.querySelector('.drop2');
    drop.innerHTML=`${ic('upload',22)}<p>选择或拖入 Markdown、纯文本<br><span class="small muted">≤ 200,000 字。PDF 请先在论文面板导入，再用「加入学习」。</span></p>
      <input type="file" accept=".md,.markdown,.txt,text/plain,text/markdown" aria-label="选择文件"><span class="small" role="status"></span>`;
    const form=imp, pick=file=>void importFile(form,file,drop.querySelector('[role=status]'));
    drop.querySelector('input').onchange=e=>pick(e.target.files[0]);
    drop.ondragover=e=>e.preventDefault();
    drop.ondrop=e=>{ e.preventDefault(); pick(e.dataTransfer.files[0]) };
    box.querySelector('.impsteps')?.remove();
    box.querySelector('[data-act="impNext"]').disabled=true;
    return;
  }
  if (imp.src!=='research') {
    const input=box.querySelector('#impTa');
    if (input) { input.value=imp.paste||''; input.defaultValue=''; }
    box.querySelector('.impsteps')?.remove();
    box.querySelector('[data-act="impNext"]').textContent='下一步';
    return;
  }
  const host=document.createElement('div');
  host.className='impl';
  box.replaceChildren(box.querySelector('.lmh'),box.querySelector('.impsrc'),host);
  const state={form:imp,host,owner:LIVE.uid,space:S.lc,project:'',items:[]};
  const watcher=new MutationObserver(()=>{
    if (activeResearchImport(state)) return;
    watcher.disconnect();
    if (host.isConnected && imp===state.form) { imp=null; prototypeImport() }
  });
  watcher.observe(document.body,{childList:true});
  watcher.observe(document.getElementById('main'),{childList:true});
  paintResearchImport(state);
  host.addEventListener('change',e=>{
    if (state.saving || !activeResearchImport(state)) return;
    if (e.target.matches('[data-project]')) {
      state.project=e.target.value;
      void loadResearchImport(state);
    } else if (e.target.name==='material') {
      state.selected=state.items[Number(e.target.value)];
      host.querySelector('[data-import-review]').disabled=!state.selected;
    }
  });
  host.addEventListener('click',e=>{
    const btn=e.target.closest('button');
    if (!btn || state.saving || !activeResearchImport(state)) return;
    if (btn.hasAttribute('data-import-reload')) void loadResearchImport(state);
    if (btn.hasAttribute('data-import-review') && state.selected) {
      state.review=true; paintResearchImport(state);
    }
    if (btn.hasAttribute('data-import-back')) { state.review=false; paintResearchImport(state) }
    if (btn.hasAttribute('data-import-confirm')) void commitResearchImport(state);
  });
};
function activeResearchImport(s) {
  return LIVE.on && LIVE.uid===s.owner && s.form===imp && imp.src==='research' && s.host.isConnected &&
    S.ws==='learning' && S.lc===s.space && realCourse();
}
function paintResearchImport(s) {
  const course=activeResearchImport(s);
  if (!course) return;
  const projects=Array.from(researchProjects).filter(([id])=>sourceProject(id,s.owner));
  const selected=s.selected;
  if (s.review && selected) {
    s.host.innerHTML=`<div class="kbox" style="overflow-wrap:anywhere">
      <b>${esc(selected.title)}</b><p class="small">${esc(researchProjects.get(s.project))} · ${researchLabel(selected)} · 修订 ${selected.revision}</p>
      <p class="small">作为参考资料保存到「${esc(course.title)}」。保留此版本，不自动同步修改或提交抽取任务。以后批准写作时，写作 Bot 可以读取材料摘录。</p></div>
      <div class="impbtns"><button class="btn sm2" data-import-back>上一步</button>
      <button class="btn primary sm2" data-import-confirm>确认导入</button></div>`;
    return;
  }
  s.host.innerHTML=`<label class="small">科研项目<select class="field" data-project>
    <option value="">请选择项目</option>${projects.map(([id,name])=>
      `<option value="${esc(id)}" ${s.project===id?'selected':''}>${esc(name)}</option>`).join('')}</select></label>
    ${s.error?uiState('error',s.error):s.loading?uiState('loading','正在读取研究库…',{lines:3}):
      !projects.length?'<p class="small muted">暂无可用科研项目，请稍后重试。</p>':
      !s.project?'':s.items.map((m,i)=>`<label class="chk" style="overflow-wrap:anywhere">
        <input type="radio" name="material" value="${i}" ${m===selected?'checked':''}>
        <span>${esc(m.title)} <span class="small muted">${researchLabel(m)} · 修订 ${m.revision}</span></span></label>`).join('')||
      '<p class="small muted">此项目暂无可导入的文档或发现。</p>'}
    <div class="impbtns"><button class="btn sm2" data-import-reload ${s.loading?'disabled':''}>重新加载</button>
      <button class="btn primary sm2" data-import-review ${selected?'':'disabled'}>下一步</button></div>`;
}
async function loadResearchImport(s) {
  const ticket=s.ticket={}, project=s.project;
  const active=()=>activeResearchImport(s) && s.ticket===ticket;
  Object.assign(s,{items:[],selected:null,error:'',loading:!!project});
  paintResearchImport(s);
  if (!project) return;
  try {
    await learningOwner(s.owner);
    if (!active() || !sourceProject(project,s.owner) || !researchProjects.has(project)) return;
    const items=await API.get(learningResearchPath+'materials?project_id='+encodeURIComponent(project));
    if (!active()) return;
    await learningOwner(s.owner);
    if (!active()) return;
    if (!Array.isArray(items) || items.length>200 ||
        !items.every(m=>researchRef(m) && typeof m.title==='string' && m.title.trim() &&
          typeof m.onboarding==='boolean' && (m.kind==='doc'?researchId(m.snapshot_version_id):m.snapshot_version_id===null)) ||
        new Set(items.map(m=>m.kind+m.key)).size!==items.length) throw Error();
    s.items=items;
  } catch { s.error='无法读取研究库，请重新加载。' }
  finally { if (active()) { s.loading=false; paintResearchImport(s) } }
}
async function commitResearchImport(s) {
  if (!s.review || !s.selected || s.saving || !s.items.includes(s.selected)) return;
  s.saving=true;
  const {kind,key,revision,snapshot_version_id}=s.selected;
  const controls=s.host.closest('.lmbox').querySelectorAll('button:not(:disabled)');
  controls.forEach(btn=>btn.disabled=true);
  try {
    await learningOwner(s.owner);
    if (!activeResearchImport(s)) return;
    if (!sourceProject(s.project,s.owner) || !researchProjects.has(s.project)) throw Error();
    const source=await API.post(learningResearchPath+'sources',
      {project_id:s.project,kind,key,revision,snapshot_version_id,space_id:s.space});
    if (!activeResearchImport(s)) return;
    await learningOwner(s.owner);
    if (!activeResearchImport(s)) return;
    if (!researchId(source?.id) || source.space_id!==s.space || source.kind!=='research' ||
        typeof source.title!=='string' || source.status!=='ready') throw Error();
    const prior=LEARN.sources.get(s.space)||[];
    // Existing suggestions belong to earlier extraction tasks.
    LEARN.sources.set(s.space,[source,...prior.filter(r=>r.id!==source.id)]);
    imp=null; prototypeImport(); render(); toast('已保存研究库资料');
  } catch (err) {
    if (!activeResearchImport(s)) return;
    s.error=err.status===409?'材料已变更或内容已导入，请重新加载后核对。':'无法确认导入结果，请核对资料后重新加载。';
    Object.assign(s,{items:[],selected:null,review:false,saving:false});
    controls.forEach(btn=>btn.disabled=false);
    paintResearchImport(s);
  }
}
