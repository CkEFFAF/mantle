/* R-13: immutable code references from the latest project archive. A name,
 * URL or device path alone is never evidence of repository membership. */
function researchCodeRef(ref) {
  if (!ref || !researchId(ref.repo_id ?? ref.repo) ||
      (ref.repo_id && ref.repo && ref.repo !== ref.repo_id) ||
      typeof ref.commit !== 'string' || !/^[0-9a-f]{40}$/.test(ref.commit) ||
      typeof ref.path !== 'string' || ref.path.length > 1024 ||
      /[\\:\x00-\x1f\x7f]/.test(ref.path) ||
      ref.path.split('/').some(p => !p || p==='.' || p==='..' || p.toLowerCase()==='.git')) return null;
  const lines = ref.lines;
  if (lines != null && (!Array.isArray(lines) || lines.length!==2 || !lines.every(Number.isSafeInteger) ||
      lines[0]<1 || lines[1]<lines[0])) return null;
  const repo = ref.repo_id ?? ref.repo;
  return {repo, commit:ref.commit, path:ref.path, key:repo+'@'+ref.commit+':'+ref.path,
    range:lines ? lines.join('–') : '文件', role:['impl','config','data'].includes(ref.role) ? ref.role : ''};
}
function researchCodeIndex(state,repos) {
  const files = new Map(), byVariant = new Map();
  let omitted = 0;
  for (const v of state.variants.values()) {
    const keys = new Set();
    for (const raw of v.code_refs || []) {
      const ref = researchCodeRef(raw);
      if (!ref || !repos.has(ref.repo)) { omitted++; continue }
      if (!files.has(ref.key)) files.set(ref.key,{...ref, name:repos.get(ref.repo), refs:[]});
      files.get(ref.key).refs.push({id:v.id,range:ref.range,role:ref.role});
      keys.add(ref.key);
    }
    byVariant.set(v.id,[...keys]);
  }
  return {files,byVariant,omitted};
}
function liveCodePaint() {
  for (const host of document.querySelectorAll('[data-live-code]')) host.outerHTML = liveCodePanel();
  for (const host of document.querySelectorAll('[data-code-chips]')) {
    const v = researchCurrent?.variants.get(host.dataset.codeChips);
    if (v) host.innerHTML = researchCodeChips(v);
  }
}
// The file that was clicked, else the first one of that variant.
function codeStart(state,code) {
  const keys = code?.byVariant?.get(state.codeOrigin || state.variant) || [];
  return keys.includes(state.codeKey) ? state.codeKey : keys[0];
}
async function liveCodeBind() {
  const state = researchCurrent;
  if (!state || state.loading || state.error || !document.querySelector('[data-live-code],[data-code-chips]')) return;
  if (state.code) return liveCodeCards(state);
  const code = state.code = {busy:true};
  const current = () => state === researchCurrent && state.code === code;
  const repos = new Map();
  try {
    const rows = await API.get('/v1/research/repos?scope='+encodeURIComponent(state.scope));
    if (!current()) return;
    for (const row of rows) {
      if (row.scope_id === state.scope && researchId(row.id)) repos.set(row.id,row.name);
    }
    Object.assign(code,researchCodeIndex(state,repos));
    const key = codeStart(state,code);
    code.index = key ? [...code.files.keys()].indexOf(key) : state.codeOrigin ? -1 : 0;
  } catch { code.error = true }
  finally {
    code.busy = false;
    if (current()) liveCodePaint();
  }
  if (code.error || !current()) return;
  code.repos = repos;
  await liveCodeCards(state);
}
// The cards are only read once the panel is open.
async function liveCodeCards(state) {
  const code = state.code, current = () => state === researchCurrent && state.code === code;
  if (!code.repos || code.reading || !document.querySelector('[data-live-code]')) return;
  code.reading = true;
  const cards = await codeCards(code.repos,current);
  if (!current()) return;
  code.cards = cards;
  liveCodePaint();
}
function liveCodePanel() {
  const state = researchCurrent, code = state?.code;
  const refresh = '<button class="btn sm2" data-research-refresh>'+ic('refresh',14)+'刷新</button>';
  const files = [...(code?.files?.values() || [])], file = files[code?.index];
  const omitted = code?.omitted ? `${code.omitted} 条引用无法核实仓库或路径，已隐藏。` : '';
  if (!file) {
    const reason = state?.error || code?.error ? '代码引用加载失败' :
      !LIVE.on || state?.loading || (state && !code) || code?.busy ? '正在读取代码引用…' :
      !state ? '请选择科研项目' : code.index === -1 ? '此变体暂无可核实的代码引用' : omitted || '当前项目的实验变体还没有代码引用';
    const loading = reason === '正在读取代码引用…', failed = reason === '代码引用加载失败';
    const view = uiState(loading ? 'loading' : failed ? 'error' : 'empty', reason, {icon:'code',compact:loading,art:'list',hint:failed||loading?'':'变体记下仓库、提交和文件后，这里按文件列出改动，并标出是哪个变体用的。'});
    if (!loading) return `<div class="xcode" data-live-code><div class="xpath"><b>代码</b><span style="margin-left:auto">${codeBack()}${refresh}</span></div>${view}${codeCardsHtml(code)}</div>`;
    return `<div class="xcode" data-live-code><div class="xpath">${view}${refresh}${codeBack()}</div>${codeCardsHtml(code)}</div>`;
  }
  const tabs = files.map((f,i)=>`<button data-code-tab="${i}" aria-pressed="${i===code.index}" title="${esc(f.name)} · ${esc(f.path)} · ${f.commit}">
    ${ic('code',13)}${esc(f.path.split('/').pop())} · ${f.commit.slice(0,8)}</button>`).join('');
  const users = new Set();
  const refs = file.refs.map(ref=>{
    users.add(ref.id);
    const v = state.variants.get(ref.id);
    const role = {impl:'实现',config:'配置',data:'数据'}[ref.role] || '引用';
    return `<tr><td class="ln num">${ref.range}</td><td class="mk">${role}</td><td><button class="lk" data-research-variant="${v.id}">${esc(state.ideas.get(v.idea_id).slug)} / ${esc(v.slug)}</button> ${esc(v.title)}</td></tr>`;
  }).join('');
  const observed = new Set(), parents = new Set();
  for (const id of users) {
    const v = state.variants.get(id), parent = state.variants.get(v.parent_id);
    if (parent && v.idea_id===parent.idea_id) {
      for (const key of code.byVariant.get(parent.id) || []) {
        const old = code.files.get(key);
        if (old.repo===file.repo && old.path===file.path && old.commit!==file.commit) parents.add(old);
      }
    }
    const runs = state.runs.get(id);
    if (!Array.isArray(runs)) continue;
    for (const row of runs) {
      const git = row.snapshot?.git;
      if (git?.commit === file.commit && (!git.repo_id || git.repo_id === file.repo) &&
          typeof git.branch==='string' && /^[\p{L}\p{N}/_.-]{1,180}$/u.test(git.branch))
        observed.add(git.branch + (git.dirty === true ? '（有未提交改动）' : ''));
    }
  }
  const previous = [...parents].map(old=>`<button class="lk" data-code-tab="${files.indexOf(old)}">父变体 · ${old.commit.slice(0,8)}</button>`).join('');
  return `<div class="xcode" data-live-code><div class="xcodeh"><div class="xfiles">${tabs}</div>
    <div class="xpath"><b style="overflow-wrap:anywhere">${esc(file.name)} / ${esc(file.path)}</b>
    <span class="small muted">提交 <code title="${file.commit}">${file.commit.slice(0,12)}</code></span>
    <button class="btn sm2" data-code-copy style="margin-left:auto">${ic('copy',14)}复制引用</button>${refresh}${codeBack()}</div></div>
    <div class="xpath"><span class="small muted">${observed.size ? '已加载运行的分支 · '+esc([...observed].join('、')) : '已加载的运行中暂无匹配分支'}</span>${previous}</div>
    <div class="pad"><h4>被这些变体引用 · ${users.size}</h4><div class="xsrc"><table><tbody>${refs}</tbody></table></div>
    <p class="small muted" role="status">${omitted}关键类的源码见下方「基准代码库」；逐行差异尚未接入。</p></div>${codeCardsHtml(code)}</div>`;
}
document.addEventListener('click',async event=>{
  const b = event.target.closest('[data-code-origin],[data-code-tab],[data-code-copy]');
  const state = researchCurrent, code = state?.code;
  if (!b || !state || state.loading || S.ws !== 'research') return;
  if (b.dataset.codeOrigin) {
    if (!state.variants.has(b.dataset.codeOrigin)) return;
    state.codeOrigin = b.dataset.codeOrigin;
    state.codeKey = b.dataset.codeKey;
    const key = codeStart(state,code);
    if (code?.files) code.index = [...code.files.keys()].indexOf(key);
    if (S.fs && S.fs !== 'code') { S.fsBack = S.fs; S.fs = 'code'; render(); return }
    openPanel('code');
    renderMain();
    return;
  }
  if (!code?.files || !b.closest('[data-live-code]')) return;
  const files = [...code.files.values()];
  if (b.hasAttribute('data-code-tab')) {
    const i = Number(b.dataset.codeTab);
    if (files[i]) { code.index = i; liveCodePaint() }
  } else if (files[code.index]) {
    try {
      await navigator.clipboard.writeText(files[code.index].key);
      if (state === researchCurrent) toast('已复制代码引用');
    } catch { if (state === researchCurrent) toast('无法访问剪贴板') }
  }
});

/* m32 §4.17 codebase cards: what a newcomer (person or bot) needs before discussing changes —
 * datasets, model architecture, losses, entry points, and the written overview. Code is shown
 * only from excerpts the owner's device chose to share; nothing here reads device paths. */
async function codeCards(repos,current) {
  const out = [];
  for (const [id,name] of [...repos].slice(0,6)) {
    if (!current()) break;
    try {
      const card = await API.get('/v1/research/repos/'+id+'/card');
      if (card?.repo_id!==id || !card.card || typeof card.card!=='object' || Array.isArray(card.card)) continue;
      const {commit, summary, scanned_at, version} = card;
      const excerpts = Array.isArray(card.excerpts) ? card.excerpts.filter(e=>typeof e?.id==='string' &&
        typeof e.path==='string' && e.id.split('/').every(part=>part && part!=='.' && part!=='..')) : [];
      out.push({id,name,commit,summary:typeof summary==='string'?summary:'',scanned_at,version,excerpts,card:card.card});
    } catch (err) { if (err?.status && err.status!==404) out.push({id,name,error:true}) }
  }
  return out;
}
function codeBack() {
  return S.fs==='code' && S.fsBack ? `<button class="btn sm2" data-code-back>${ic('chevL',14)}返回${esc(PN[S.fsBack]?.[0] || '')}</button>` : '';
}
const codeStr = (v,n=200) => typeof v==='string' ? esc(v.slice(0,n)) : '';
function codeExcerptBtn(card,id,label='看源码') {
  return typeof id==='string' && card.excerpts?.some(e=>e.id===id) ?
    `<button class="lk" data-code-excerpt="${esc(id)}" data-code-repo="${card.id}">${ic('code',12)}${label}</button>` : '';
}
function codeCardHtml(card) {
  if (card.error) return `<div class="ccard"><b>${esc(card.name)}</b><p class="small muted">代码库卡片暂时无法读取。</p></div>`;
  const c = card.card, list = k => Array.isArray(c[k]) ? c[k].filter(v=>v!=null) : [];
  const fw = list('frameworks').map(f=>`<span class="tag">${codeStr(f,30)}</span>`).join('');
  const datasets = list('datasets').slice(0,12).map(d=>`<li><b>${codeStr(d.name,80)}</b>
    <span class="small muted">${codeStr(d.path,160)}${Array.isArray(d.init_args)&&d.init_args.length?` · (${d.init_args.slice(0,8).map(a=>codeStr(a,30)).join(', ')})`:''}</span>
    ${d.doc?`<div class="small">${codeStr(d.doc)}</div>`:''} ${codeExcerptBtn(card,d.excerpt)}</li>`).join('');
  const models = list('models').slice(0,12).map(m=>{
    const subs = (Array.isArray(m.submodules)?m.submodules:[]).slice(0,30).filter(x=>Array.isArray(x)&&x.length===2)
      .map(([a,b])=>`<tr><td class="mk">${codeStr(String(a),60)}</td><td><code>${codeStr(String(b),120)}</code></td></tr>`).join('');
    const args = Array.isArray(m.forward_args) ? m.forward_args.slice(0,10).map(a=>codeStr(String(a),30)).join(', ') : '';
    return `<div class="cmodel"><div class="row"><b>${codeStr(m.name,80)}</b><span class="small muted">${codeStr(m.path,160)}</span>${codeExcerptBtn(card,m.excerpt)}</div>
      ${m.doc?`<div class="small">${codeStr(m.doc)}</div>`:''}
      ${subs?`<div class="xsrc"><table><tbody>${subs}</tbody></table></div>`:''}
      ${args?`<div class="small muted">forward(${args})</div>`:''}</div>`;
  }).join('');
  const losses = list('losses').slice(0,8).map(l=>`<li><b>${codeStr(l.name,80)}</b> <span class="small muted">${codeStr(l.path,160)}</span> ${codeExcerptBtn(card,l.excerpt)}</li>`).join('');
  const entry = list('entry').slice(0,8).map(e=>`<li><code>${codeStr(e.path,160)}</code> <span class="tag">${{train:'训练',eval:'评估',script:'脚本'}[e.kind]||'入口'}</span>
    ${Array.isArray(e.flags)&&e.flags.length?`<span class="small muted">${e.flags.slice(0,12).map(f=>codeStr(String(f),40)).join(' ')}</span>`:''}</li>`).join('');
  const warn = list('warnings').length ? `<p class="small" style="color:var(--amber)">${list('warnings').length} 处配置字段疑似密钥，导出开源时会自动打码。</p>` : '';
  const when = card.scanned_at ? new Date(card.scanned_at).toLocaleString('zh-CN') : '—';
  return `<div class="ccard" data-code-card="${card.id}">
    <div class="row"><b>${ic('db',14)}${esc(card.name)}</b><span class="small muted">提交 <code>${codeStr(card.commit,12) || '未知'}</code> · 扫描于 ${esc(when)}</span>${fw}</div>
    <div class="csum"><h5>概述 <button class="lk" data-code-summary="${card.id}">${ic('pen',12)}编辑</button></h5>
      ${card.summary?`<p style="white-space:pre-wrap">${esc(card.summary)}</p>`:'<p class="small muted">还没有概述。写清数据是什么、模型怎么工作、改哪里，新 Bot 会先读这里。</p>'}</div>
    ${datasets?`<h5>数据集</h5><ul class="clist">${datasets}</ul>`:''}
    ${models?`<h5>模型结构</h5>${models}`:''}
    ${losses?`<h5>损失</h5><ul class="clist">${losses}</ul>`:''}
    ${entry?`<h5>入口</h5><ul class="clist">${entry}</ul>`:''}${warn}</div>`;
}
function codeCardsHtml(code) {
  if (!code || code.busy || !Array.isArray(code.cards)) return '';
  const help = '<p class="small muted">在设备上运行 <code>python -m mantle_sdk codebase scan --repo 名称 --push</code> 生成卡片；开源时用 <code>codebase export --out 目录</code>。</p>';
  const blank = '<div class="ccghost" aria-hidden="true">'+['数据集','模型结构','损失','入口'].map(t=>`<div><h5>${t}</h5><i></i><i></i><i></i></div>`).join('')+'</div>'+help;
  return `<div class="pad ccards"><h4>基准代码库 · 数据集与网络结构</h4>${code.cards.map(codeCardHtml).join('') || blank}${code.cards.length?help:''}</div>`;
}
function codeViewer(title,body) {
  document.getElementById('codeov')?.remove();
  const d = document.createElement('div');
  d.id = 'codeov'; d.className = 'codeov'; d.setAttribute('role','dialog'); d.setAttribute('aria-label',title);
  d.innerHTML = `<div class="codeovh"><b style="overflow-wrap:anywhere">${esc(title)}</b>
    <button class="btn sm2" data-codeov-copy>${ic('copy',14)}复制</button><button class="btn sm2" data-codeov-close>关闭 <kbd>Esc</kbd></button></div>
    <div class="codeovb scroll">${body}</div>`;
  (document.querySelector('#main .fsov') || document.getElementById('main')).appendChild(d);
  d.querySelector('[data-codeov-close]').onclick = () => d.remove();
  d.querySelector('[data-codeov-close]').focus();
  return d;
}
document.addEventListener('keydown',e=>{
  const d = e.key==='Escape' && document.getElementById('codeov');
  if (d) { e.preventDefault(); e.stopImmediatePropagation(); d.remove() }
},true);
async function codeExcerpt(repo,excerpt,current) {
  const ex = await API.get('/v1/research/repos/'+repo+'/card/excerpts/'+excerpt.id.split('/').map(encodeURIComponent).join('/'));
  if (!current()) return;
  if (typeof ex?.code!=='string' || ex.path!==excerpt.path) throw new Error('excerpt');
  const start = Number.isSafeInteger(ex.start) && ex.start>0 ? ex.start : 1;
  const lines = ex.code.split('\n').map((l,i)=>`<tr><td class="ln num">${start+i}</td><td><code>${esc(l) || ' '}</code></td></tr>`).join('');
  const d = codeViewer(`${ex.path} · ${ex.name || ''}`,`<table class="codetab"><tbody>${lines}</tbody></table>`);
  d.querySelector('[data-codeov-copy]').onclick = async () => {
    try { await navigator.clipboard.writeText(ex.code); toast('已复制源码') } catch { toast('无法访问剪贴板') }
  };
}
function codeSummaryEdit(card,current) {
  const d = codeViewer(card.name+' · 概述',`<div class="pad"><textarea class="field" rows="14" maxlength="8000" style="width:100%" data-codeov-text></textarea>
    <p class="small muted">数据是什么、模型怎么工作、训练入口、可以改哪里。Bot 讨论创新时会先读到它（不含源码）。</p>
    <div class="wrap"><button class="btn primary sm2" data-codeov-save>保存</button><span class="small muted" role="status" data-codeov-status></span></div></div>`);
  const text = d.querySelector('[data-codeov-text]'), status = d.querySelector('[data-codeov-status]');
  text.value = card.summary || '';
  d.querySelector('[data-codeov-copy]').remove();
  d.querySelector('[data-codeov-save]').onclick = async e => {
    if (!current() || !d.isConnected) return;
    e.target.disabled = true; status.textContent = '正在保存…';
    try {
      const saved = await API.req('PUT','/v1/research/repos/'+card.id+'/card/summary',{summary:text.value,version:card.version});
      if (!current()) return;
      if (saved?.repo_id!==card.id || typeof saved.summary!=='string' ||
          !Number.isSafeInteger(saved.version) || saved.version<card.version) throw new Error('card');
      Object.assign(card,{summary:saved.summary,version:saved.version});
      liveCodePaint();
      if (d.isConnected) { d.remove(); toast('概述已保存') }
    } catch (err) {
      if (!current() || !d.isConnected) return;
      status.textContent = err?.code==='version_conflict' ? '卡片已被更新，请刷新后再改。' : '保存失败';
      e.target.disabled = false;
    }
  };
}
document.addEventListener('click',event=>{
  const b = event.target.closest('[data-code-excerpt],[data-code-summary],[data-code-back]');
  const state = researchCurrent, code = state?.code;
  if (!b || S.ws!=='research' || !b.closest('[data-live-code]')) return;
  if (b.hasAttribute('data-code-back')) { S.fs = S.fsBack; S.fsBack = null; render(); return }
  const card = code?.cards?.find(c=>c.id===(b.dataset.codeRepo || b.dataset.codeSummary));
  if (!card) return;
  const intent = code.viewer = {};
  const current = () => state===researchCurrent && state.code===code && code.viewer===intent &&
    S.ws==='research' && !!document.querySelector('[data-live-code]');
  if (b.dataset.codeSummary) { codeSummaryEdit(card,current); return }
  const excerpt = card.excerpts?.find(e=>e.id===b.dataset.codeExcerpt);
  if (!excerpt) return;
  b.disabled = true;
  codeExcerpt(card.id,excerpt,current).catch(()=>{
    if (current()) toast('源码片段读取失败');
  }).finally(()=>{ b.disabled = false });
});
