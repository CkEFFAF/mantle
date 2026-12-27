// What the queue panel needs once it is open: who takes work, why an item waits, how one ended,
// and the changes a person makes. Loaded with the panel, so the first screen does not carry it.
export function mountQueue({ API, esc, ic, toast, natural, name, now, current, load, paint }) {
  // Names are optional: without them a device shows the end of its id.
  async function names(q) {
    q.names ||= new Map();
    if (!q.devices.some(d => !q.names.has(d.device_id))) return;
    try {
      const page = await API.get('/v1/devices?limit=100');
      for (const d of page.items) if (typeof d?.id === 'string') q.names.set(d.id, String(d.name || '').slice(0,120));
      if (current(q) && !q.drag) paint();
    } catch { /* The queue remains usable. */ }
  }
  const device = (q, id) => q.names?.get(id) || '设备 ' + id.slice(-6);

  // One change to the queue, then the state the server has now.
  async function change(q, send, done, quiet) {
    if (!current(q) || q.saving) return '正在保存别的改动';
    q.request++;
    q.saving = true;
    paint();
    let failed = '';
    try { await send() }
    catch (error) { failed = error?.status === 409 ? '它的状态刚刚变了，已更新' : error?.status === 422 ? '填的数不合适，请检查' : '没有成功，请重试' }
    if (!current(q)) return failed;
    q.saving = false;
    if (!failed || !quiet) toast(failed || done);
    await load(q.scope);
    return failed;
  }

  // What a run takes. Runs from before the modes have none written down.
  const mode = n => n.mode || (n.gpus === 0 ? 'cpu' : 'exclusive');
  const cards = n => natural(n.gpus) ? n.gpus : 1, num = n => Number.isFinite(n) && n > 0;
  function need({ need: n }) {
    const kind = mode(n), many = cards(n);
    return [kind === 'cpu' ? '只用 CPU' : kind === 'shared' ? `共用 ${many > 1 ? many + ' 张卡，每张 ' : ''}${n.gpu_mem_gb} GB` : `独占 ${many} 张卡`,
      num(n.cpus) && n.cpus + ' 线程', num(n.ram_gb) && '内存 ' + n.ram_gb + ' GB'].filter(Boolean).join(' · ');
  }
  function why(row, changed) {
    const n = row.need, kind = mode(n);
    const card = kind === 'cpu' ? 'CPU' : kind === 'shared' ? '等卡上有位置' : '等 ' + cards(n) + ' 张空卡';
    return !changed && { held: '队列已暂停', offline: '设备没在接活', unplaceable: '没有合适的设备', behind: '等前面的', soon: '马上开始',
      no_memory: '显存不够，在等', no_host: 'CPU 或内存不够，在等' }[row.why] || card;
  }
  const tool = (label, off) => `<button class="iconbtn sm" data-rq="need" aria-label="改资源 ${label}" title="改资源" ${off ? 'disabled' : ''}>${ic('gauge', 14)}</button>`;

  // The window where a person changes what a waiting run needs.
  const MODES = [['exclusive', '独占整卡', '等到有整张空卡才开始，跑的时候别的实验不会进来。'],
    ['shared', '共用一张卡', '显存够就和别的实验挤在一张卡上，各自会慢一些。'],
    ['cpu', '只用 CPU', '不占卡。写上线程和内存，不够时会等。']];
  const FIELDS = [['gpu_mem_gb', '每张卡要多少显存', 'GB', 'shared', '填实测峰值'], ['max_per_card', '一张卡最多几个实验', '个', 'shared', '2'],
    ['gpus', '用几张卡', '张', 'exclusive shared', '1'], ['min_mem_gb', '只用显存不小于', 'GB', 'exclusive', '不限'],
    ['cpus', 'CPU 线程', '个', 'exclusive shared cpu', '不限'], ['ram_gb', '内存', 'GB', 'exclusive shared cpu', '不限']];
  let win = null;
  function shut() { const at = win?.id; win?.el.remove(); win = null; if (at) document.querySelector(`[data-live-queue] [data-qv="${CSS.escape(at)}"] [data-rq="need"]`)?.focus({ preventScroll: true }) }
  async function edit(q, row, from) {
    const { movable } = await import('/studio/desk-windows.js?v=__WINDOWS_TAG__');
    shut();
    const n = row.need, el = document.createElement('section'), title = '资源：' + name(row);
    let kind = mode(n);
    if (!document.getElementById('qneed-css')) document.head.append(Object.assign(document.createElement('style'), { id: 'qneed-css', textContent: `
.qneed form{display:flex;flex-direction:column;gap:12px}.qneed .seg2{align-self:stretch}.qneed .seg2 button{flex:1;padding:0 6px}.qneed p{margin:0;line-height:1.6}
.qneed label{display:grid;grid-template-columns:minmax(0,1fr) 116px 22px;align-items:center;gap:8px;font-size:13.5px}.qneed label[hidden]{display:none}.qneed .field{height:34px}.qneed label small{color:var(--muted)}.qneed label.wide{grid-template-columns:minmax(0,1fr) 146px}
.qneed .bad{color:var(--rose)}.qneed footer{display:flex;justify-content:flex-end;gap:8px}@media(max-width:760px){.qneed .field,.qneed .seg2 button{height:40px;font-size:16px}.qneed .seg2 button{font-size:14px}}` }));
    el.className = 'xm-win fwin qneed'; el.tabIndex = -1; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', title);
    const places = [...new Set([...(q.devices || []).map(d => d.device_id), ...(n.device_id ? [n.device_id] : [])])];
    el.innerHTML = `<div class="xm-win-h" tabindex="0" title="按住拖动"><h3>${esc(title)}</h3><button type="button" class="iconbtn" data-need-close aria-label="关闭小窗">${ic('x', 16)}</button></div>
      <div class="xm-win-b scroll"><form novalidate><div class="seg2" role="group" aria-label="怎么用卡">${MODES.map(m => `<button type="button" data-need-mode="${m[0]}">${m[1]}</button>`).join('')}</div><p class="small muted"></p>
      ${FIELDS.map(([key, text, unit, , hint]) => `<label data-for="${key}"><span>${text}</span><input class="field" name="${key}" type="number" inputmode="decimal" min="0" step="any" placeholder="${hint}" value="${num(n[key]) ? n[key] : ''}"><small>${unit}</small></label>`).join('')}
      <label class="wide"><span>在哪台设备跑</span><select class="field" name="device_id"><option value="">都可以</option>${places.map(id => `<option value="${esc(id)}"${id === n.device_id ? ' selected' : ''}>${esc(device(q, id))}</option>`).join('')}</select></label>
      <p class="small bad" role="alert" hidden></p><footer><button type="button" class="btn sm2" data-need-close>取消</button><button class="btn primary sm2">保存</button></footer></form></div>`;
    document.body.append(el);
    win = { el, id: row.id };
    const form = el.querySelector('form'), bad = el.querySelector('.bad');
    const show = () => {
      for (const b of el.querySelectorAll('[data-need-mode]')) b.setAttribute('aria-pressed', String(b.dataset.needMode === kind));
      el.querySelector('p').textContent = MODES.find(m => m[0] === kind)[2];
      for (const [key, , , where] of FIELDS) el.querySelector(`[data-for="${key}"]`).hidden = !where.split(' ').includes(kind);
    };
    const put = movable(el, '.xm-win-h', () => {});
    show();
    const r = from?.getBoundingClientRect() || { left: innerWidth / 3, bottom: 90, top: 90 }, high = el.offsetHeight;
    if (innerWidth > 760) put(r.right - el.offsetWidth, r.bottom + 8 + high < innerHeight ? r.bottom + 8 : r.top - high - 8);
    el.focus({ preventScroll: true });
    el.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); shut() } });
    el.addEventListener('click', e => {
      if (e.target.closest('[data-need-close]')) return shut();
      const b = e.target.closest('[data-need-mode]');
      if (b) { kind = b.dataset.needMode; bad.hidden = true; show() }
    });
    form.onsubmit = async e => {
      e.preventDefault();
      const body = { mode: kind, device_id: form.elements.device_id.value || null };
      let wrong = '';
      for (const [key, text, , where] of FIELDS) {
        if (!where.split(' ').includes(kind)) continue;
        const raw = form.elements[key].value.trim(), value = Number(raw);
        // A box the browser could not read as a number says it is empty.
        if (form.elements[key].validity.badInput || raw && !(value > 0) || raw && ['gpus', 'max_per_card'].includes(key) && !(Number.isInteger(value) && value <= 16)) wrong ||= `「${text}」填的不是合适的数`;
        body[key] = raw ? value : key === 'gpus' ? 1 : null;
      }
      if (kind === 'shared' && !wrong && !body.gpu_mem_gb) wrong = '共用一张卡时，要写每张卡要多少显存';
      const fail = wrong || await change(q, () => API.req('PATCH', '/v1/research/queue/items/' + encodeURIComponent(row.id), body), '资源已改，按新的需要安排', true);
      if (!fail) return win?.el === el && shut();
      bad.textContent = fail; bad.hidden = false;
    };
  }
  function bar(q, changed) {
    const places = (q.devices || []).map(d => `<span class="qdev${d.online ? '' : ' off'}">${esc(device(q, d.device_id))}
      <small>${!d.online ? '没在接活' : d.free ? '空 ' + d.free + ' / ' + d.gpus + ' 张' : d.gpus + ' 张都在用'}</small></span>`).join('');
    if (!places && q.draft.length < 2) return '';
    return `<div class="qdevs">${places}<label class="qskip"><span class="switch"><input type="checkbox" data-rq-skip ${q.backfill ? 'checked' : ''} ${q.saving || changed ? 'disabled' : ''} aria-label="前面的等卡时，让后面能跑的先跑"><span></span></span>能跑的先跑</label></div>`;
  }
  function past(row, label, lock) {
    const said = { failed: '失败' + (Number.isSafeInteger(row.code) ? '（退出码 ' + row.code + '）' : ''), stopped: '已停止', lost: '中断，进程不在了' };
    const ended = row.state === 'cancelled' ? '已取消' : row.state === 'failed_to_start' ? '启动失败' : said[row.outcome] || '已完成';
    const bad = row.state === 'failed_to_start' || ['failed', 'lost'].includes(row.outcome);
    return `<span class="qpast${bad ? ' bad' : ''}"><button class="lk lk-var" data-rq="open" data-variant="${esc(row.variant)}">
      ${ic('history', 14)}<span class="lsub">${label} · ${ended}</span></button>
      <button class="iconbtn sm" data-rq="again" data-id="${esc(row.id)}" aria-label="重新排队 ${label}" title="重新排队" ${lock ? 'disabled' : ''}>${ic('refresh', 13)}</button></span>`;
  }
  function act(q, kind, b) {
    const at = '/v1/research/queue/items/';
    if (kind === 'again') return void change(q, () => API.req('POST', at + encodeURIComponent(b.dataset.id) + '/requeue'), '已排到最后');
    const row = q.queued.find(x => x.id === b.closest('[data-qv]').dataset.qv);
    if (row && kind === 'need') return void edit(q, row, b);
    if (row) void uiAsk(`不跑「${name(row)}」了？可以在最近完成里重新排队。`, '取消排队', true).then(yes => {
      if (yes) void change(q, () => API.req('DELETE', at + encodeURIComponent(row.id)), '已取消排队');
    });
  }
  document.addEventListener('change', e => {
    const box = e.target.closest?.('[data-live-queue] [data-rq-skip]'), q = now();
    if (!box || !current(q)) return;
    const on = box.checked;
    void change(q, () => API.req('PATCH', '/v1/research/queue', { scope: q.scope, backfill: on, allowed_devices: q.allowed }),
      on ? '能跑的会先跑' : '严格按顺序跑');
  });

  // Capture real queue drags before the prototype's document-level sample handlers.
  const clear = () => document.querySelectorAll('[data-live-queue] .qdrag').forEach(row =>
    row.classList.remove('before','after','dragging'));
  for (const type of ['dragstart','dragover','drop','dragend']) document.addEventListener(type, e => {
    const row = e.target.closest?.('[data-live-queue] .qdrag'), q = now();
    if (!current(q)) return;
    if (type === 'dragstart') {
      if (!row || !row.draggable) return;
      e.stopPropagation();
      q.drag = row.dataset.qv;
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', q.drag);
      row.classList.add('dragging');
      return;
    }
    if (!q.drag) return;
    e.stopPropagation();
    const source = q.drag;
    const target = row && row.dataset.qv !== source ? row.dataset.qv : null;
    if (type === 'dragover') {
      document.querySelectorAll('[data-live-queue] .qdrag:is(.before,.after)').forEach(n => n.classList.remove('before','after'));
      if (!target) return;
      e.preventDefault();
      const rect = row.getBoundingClientRect();
      row.classList.add(e.clientY < rect.top + rect.height / 2 ? 'before':'after');
      return;
    }
    q.drag = null;
    const after = row?.classList.contains('after');
    clear();
    if (q.reloadAfterDrag) { q.reloadAfterDrag = false; void load(q.scope) }
    if (type !== 'drop') return;
    e.preventDefault();
    if (!target || q.saving || q.previous || q.blocked) return;
    const moved = q.draft.find(item => item.id === source);
    const others = q.draft.filter(item => item.id !== source);
    const index = others.findIndex(item => item.id === target);
    if (!moved || index < 0) return;
    others.splice(index + Number(after), 0, moved);
    q.draft = others;
    paint();
  }, true);
  return { names, why, need, tool, bar, past, act };
}
