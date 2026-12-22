/* Choose a folder on a device, for work a bot is sent there to do (0015 §9). */
export function mountPicker({ API, esc, ic, uiState }) {
  /* Resolves to a path, '' for the usual place, or null when closed. */
  return function pick({ device, name, start = '', usual = '', title = '' }) {
    return new Promise(done => {
      const box = Object.assign(document.createElement('div'), { className: 'lmodal frw' });
      let here = '', roots = [], home = '', rows = null, problem = '', turn = 0;
      box.innerHTML = `<form class="lmbox pfbox" role="dialog" aria-modal="true" aria-label="选择文件夹"><div class="lmh"><h3>${esc(title || `在「${name}」的哪里工作`)}</h3><button type="button" class="iconbtn sm" data-pf="close" aria-label="关闭">${ic('x', 16)}</button></div>
        <div class="fppath"><input class="field" name="path" aria-label="文件夹路径" autocomplete="off" spellcheck="false"><button type="button" class="btn sm2" style="flex:none" data-pf="type">前往</button></div>
        <div class="pfroots"></div><div class="pflist scroll"></div>
        <div class="pfgo">${usual ? `<button type="button" class="btn sm2" data-pf="usual">${esc(usual)}</button>` : ''}<span class="fpgap"></span><button class="btn primary sm2" disabled>用这个文件夹</button></div></form>`;
      document.body.append(box);
      const $ = s => box.querySelector(s), form = $('form'), end = value => { box.remove(); done(value) };
      const paint = () => {
        $('.pfroots').innerHTML = [...(home ? [[home, '主目录']] : []), ...roots.slice(0, 8).map(r => [r, r === '/' ? '整个磁盘' : r])].map(([p, l]) => `<button type="button" class="btn sm2" data-pf-go="${esc(p)}">${esc(l)}</button>`).join('');
        $('.pflist').innerHTML = problem ? uiState('error', problem, {}) : !rows ? uiState('loading', '正在读取…', { lines: 4 }) : `<ul>${roots.includes(here) ? '' : `<li><button type="button" data-pf-go="${esc(parent(here))}">${ic('up', 14)}<span>上一级</span></button></li>`}${rows.map(r => `<li><button type="button" data-pf-go="${esc(r.target || join(here, r.name))}">${ic('folder', 15)}<span>${esc(r.name)}</span></button></li>`).join('')}</ul>${rows.length ? '' : '<p class="fpnote">里面没有子文件夹。</p>'}`;
        form.querySelector('.primary').disabled = !rows;
      };
      async function go(path) {
        const now = ++turn; rows = null; problem = ''; paint();
        try {
          const page = await API.get(filesApi(device) + '?' + new URLSearchParams({ path, limit: '1000' }));
          if (now !== turn) return;
          here = path; rows = page.entries.filter(e => e.kind === 'dir' && e.name[0] !== '.').sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }));
          form.elements.path.value = path; $('.pflist').scrollTop = 0;
        } catch (e) { if (now !== turn) return; problem = fileProblem(e) }
        paint();
      }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'), d = b?.dataset || {};
        if (e.target === box || d.pf === 'close') return end(null);
        if (d.pf === 'usual') return end('');
        if (d.pf === 'type') return void go(form.elements.path.value.trim());
        if (d.pfGo) void go(d.pfGo);
      });
      form.addEventListener('submit', e => { e.preventDefault(); if (form.elements.path.value.trim() !== here) return void go(form.elements.path.value.trim()); if (rows) end(here) });
      box.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Escape') end(null) });
      paint();
      void API.post('/v1/devices/' + device + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 }).then(r => {
        roots = r.ok && Array.isArray(r.data?.allowed) ? r.data.allowed.filter(v => typeof v === 'string') : [];
        home = typeof r.data?.home === 'string' && roots.some(x => inside(r.data.home, x)) ? r.data.home : '';
        if (!roots.length) { problem = '这台设备没有开放文件夹'; return paint() }
        return go(start && roots.some(x => inside(start, x)) ? start : home || roots[0]);
      }, e => { problem = fileProblem(e); paint() });
      form.elements.path.focus();
    });
  };
}
