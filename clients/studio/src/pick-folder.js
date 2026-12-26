/* Choose a folder on a device, for work a bot is sent there to do (0015 §9). */
export function mountPicker({ API, esc, ic, uiState }) {
  /* Resolves to a path, '' for the usual place, or null when closed. With `fresh` a folder that is not there yet
   * can be chosen too: the device makes it with the first file. */
  return function pick({ device, name, start = '', usual = '', title = '', fresh = false }) {
    return new Promise(done => {
      const box = Object.assign(document.createElement('div'), { className: 'lmodal frw' });
      let here = '', roots = [], home = '', rows = null, problem = '', wanted = '', turn = 0, naming = null;
      box.innerHTML = `<form class="lmbox pfbox" role="dialog" aria-modal="true" aria-label="选择文件夹"><div class="lmh"><h3>${esc(title || `在「${name}」的哪里工作`)}</h3><button type="button" class="iconbtn sm" data-pf="close" aria-label="关闭">${ic('x', 16)}</button></div>
        <div class="fppath"><input class="field" name="path" aria-label="文件夹路径" autocomplete="off" spellcheck="false"><button type="button" class="btn sm2" style="flex:none" data-pf="type">前往</button></div>
        <div class="pfroots"></div><div class="fpnew" hidden><div class="fppath"><input class="field" name="folder" aria-label="新文件夹的名称" placeholder="新文件夹的名称" maxlength="200" autocomplete="off" spellcheck="false"><button type="button" class="btn sm2" data-pf="make">新建</button><button type="button" class="btn sm2" data-pf="unname">取消</button></div><p role="alert" hidden></p></div><div class="pflist scroll"></div>
        <div class="pfgo"><button type="button" class="btn sm2" data-pf="name" disabled>${ic('plus', 13)} 新建文件夹</button>${usual ? `<button type="button" class="btn sm2" data-pf="usual">${esc(usual)}</button>` : ''}<span class="fpgap"></span><button class="btn primary sm2" disabled>用这个文件夹</button></div></form>`;
      document.body.append(box);
      const $ = s => box.querySelector(s), form = $('form'), go1 = $('.pfgo .primary'), end = value => { box.remove(); done(value) };
      const paint = () => {
        $('.pfroots').innerHTML = [...(home ? [[home, '主目录']] : []), ...roots.slice(0, 8).map(r => [r, r === '/' ? '整个磁盘' : r])].map(([p, l]) => `<button type="button" class="btn sm2" data-pf-go="${esc(p)}">${esc(l)}</button>`).join('');
        const make = fresh && wanted && rows;
        const box = $('.fpnew'), why = $('.fpnew p');
        box.hidden = !naming; why.hidden = !naming?.why; why.textContent = naming?.why || '';
        for (const x of box.querySelectorAll('input,[data-pf=make]')) x.disabled = !!naming?.busy;
        $('[data-pf=name]').disabled = !rows;
        go1.textContent = make ? '新建并使用' : '用这个文件夹';
        $('.pflist').innerHTML = (make ? `<p class="small muted">「${esc(wanted)}」现在打不开，可能还没有这个文件夹。选它会自动新建，也可以在下面另选。</p>` : '') + (problem ? uiState('error', problem, {}) : !rows ? uiState('loading', '正在读取…', { lines: 4 }) : `<ul>${roots.includes(here) ? '' : `<li><button type="button" data-pf-go="${esc(parent(here))}">${ic('up', 14)}<span>上一级</span></button></li>`}${rows.map(r => `<li><button type="button" data-pf-go="${esc(r.target || join(here, r.name))}">${ic('folder', 15)}<span>${esc(r.name)}</span></button></li>`).join('')}</ul>${rows.length ? '' : '<p class="fpnote">里面没有子文件夹。</p>'}`);
        go1.disabled = !rows || !!naming?.busy;
      };
      // A place that is not there opens the nearest one above it, instead of a dead end.
      async function go(path, missing = '') {
        const now = ++turn; rows = null; problem = ''; wanted = missing; naming = null; paint();
        try {
          const page = await API.get(filesApi(device) + '?' + new URLSearchParams({ path, limit: '1000' }));
          if (now !== turn) return;
          here = path; rows = page.entries.filter(e => e.kind === 'dir' && e.name[0] !== '.').sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }));
          form.elements.path.value = (fresh && missing) || path; $('.pflist').scrollTop = 0;
        } catch (e) {
          if (now !== turn) return;
          const up = parent(path);
          if (e?.status === 404 && up !== path && roots.some(x => inside(up, x))) return go(up, missing || path);
          problem = fileProblem(e);
        }
        paint();
      }
      // The new folder goes into the one that is shown, and is opened, so it only has to be confirmed.
      async function make() {
        if (!naming || naming.busy) return;
        const now = naming; now.busy = true; now.why = ''; paint();
        try { const made = await makeFolder(API, device, here, form.elements.folder.value); if (naming === now) await go(made) }
        catch (why) { if (naming === now) { now.busy = false; now.why = String(why); paint(); form.elements.folder.focus() } }
      }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'), d = b?.dataset || {};
        if (e.target === box || d.pf === 'close') return end(null);
        if (d.pf === 'usual') return end('');
        if (d.pf === 'name') { naming = {}; form.elements.folder.value = ''; paint(); return form.elements.folder.focus() }
        if (d.pf === 'unname') { naming = null; return paint() }
        if (d.pf === 'make') return void make();
        if (d.pf === 'type') return void go(form.elements.path.value.trim());
        if (d.pfGo) void go(d.pfGo);
      });
      form.addEventListener('submit', e => { e.preventDefault(); const typed = form.elements.path.value.trim(); if (rows && fresh && wanted && typed === wanted) return end(wanted); if (typed !== here) return void go(typed); if (rows) end(here) });
      box.addEventListener('keydown', e => { e.stopPropagation();
        if (e.target.name === 'folder' && e.key === 'Enter' && !e.isComposing) { e.preventDefault(); return void make() }
        if (e.key === 'Escape') { if (naming) { naming = null; paint() } else end(null) } });
      paint();
      void API.post('/v1/devices/' + device + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 }).then(r => {
        roots = r.ok && Array.isArray(r.data?.allowed) ? r.data.allowed.filter(v => typeof v === 'string') : [];
        home = typeof r.data?.home === 'string' && roots.some(x => inside(r.data.home, x)) ? r.data.home : '';
        if (!roots.length) { problem = `「${name}」还没有允许 Mantle 用任何文件夹。在那台电脑的终端运行 mantle device allow --all 开放整台电脑，再重新打开这个窗口`; return paint() }
        return go(start && roots.some(x => inside(start, x)) ? start : home || roots[0]);
      }, e => { problem = fileProblem(e); paint() });
      form.elements.path.focus();
    });
  };
}
