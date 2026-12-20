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
}
async function liveCodeBind() {
  const state = researchCurrent;
  if (!state || state.loading || state.error || state.code || !document.querySelector('[data-live-code]')) return;
  const code = state.code = {busy:true};
  try {
    const repos = new Map();
    if ([...state.variants.values()].some(v=>v.code_refs?.length)) {
      const rows = await API.get('/v1/research/repos?scope='+encodeURIComponent(state.scope));
      if (state !== researchCurrent || state.code !== code) return;
      for (const row of rows) {
        if (row.scope_id === state.scope && researchId(row.id)) repos.set(row.id,row.name);
      }
    }
    Object.assign(code,researchCodeIndex(state,repos));
    const key = code.byVariant.get(state.codeOrigin || state.variant)?.[0];
    code.index = key ? [...code.files.keys()].indexOf(key) : state.codeOrigin ? -1 : 0;
  } catch { code.error = true }
  finally {
    code.busy = false;
    if (state === researchCurrent && state.code === code) liveCodePaint();
  }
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
    return `<div class="xcode" data-live-code><div class="xpath"><span role="status">${reason}</span>${refresh}</div></div>`;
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
    <button class="btn sm2" data-code-copy style="margin-left:auto">${ic('copy',14)}复制引用</button>${refresh}</div></div>
    <div class="xpath"><span class="small muted">${observed.size ? '已加载运行的分支 · '+esc([...observed].join('、')) : '已加载的运行中暂无匹配分支'}</span>${previous}</div>
    <div class="pad"><h4>被这些变体引用 · ${users.size}</h4><div class="xsrc"><table><tbody>${refs}</tbody></table></div>
    <p class="small muted" role="status">${omitted}设备端源码和逐行差异尚未接入。</p></div></div>`;
}
document.addEventListener('click',async event=>{
  const b = event.target.closest('[data-code-origin],[data-code-tab],[data-code-copy]');
  const state = researchCurrent, code = state?.code;
  if (!b || !state || state.loading || S.ws !== 'research') return;
  if (b.dataset.codeOrigin) {
    if (!state.variants.has(b.dataset.codeOrigin)) return;
    state.codeOrigin = b.dataset.codeOrigin;
    const key = code?.byVariant?.get(state.codeOrigin)?.[0];
    if (code?.files) code.index = [...code.files.keys()].indexOf(key);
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
