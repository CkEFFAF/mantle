/* Files for a message: chosen, dropped on the chat or pasted. Text goes into the message, anything else to the library.
 * Loaded by group-chat.js with the first file. */
const TEXT_FILE = /\.(txt|md|markdown|csv|tsv|json|jsonl|ya?ml|toml|ini|xml|html?|css|jsx?|tsx?|mjs|py|ipynb|java|c|h|cc|cpp|hpp|rs|go|rb|php|sh|sql|tex|bib|log|diff|patch)$/i;
const INLINE_BYTES = 60000, FILE_BYTES = 200 * 1024 * 1024, MOST = 10;
// A message keeps 32 characters of the name. The ending decides how the file is shown, so the middle goes.
const shortName = name => { const end = /\.[^.]+$/.exec(name)[0]; return name.length > 32 ? name.slice(0, 31 - end.length).replace(/[\ud800-\udbff]$/, '') + '…' + end : name };
const known = new Map();   // library item -> {id, path, size, updated_at}, or {off} when it cannot be shown
const PICTURE = /\.(png|jpe?g|gif|webp|bmp|avif)$/i, PICTURE_BYTES = 15 * 2 ** 20;
const volume = n => n < 1024 ? n + ' B' : n < 2 ** 20 ? Math.round(n / 1024) + ' KB' : (n / 2 ** 20).toFixed(n < 10 * 2 ** 20 ? 1 : 0) + ' MB';

/* The files of a message as cards: a click shows the file in a window, downloading has its own button. */
const STYLE = `
.cvfc{position:relative;display:flex;align-items:center;gap:6px;width:280px;max-width:100%;margin:4px 0;padding:8px;border:1px solid var(--line);border-radius:12px;background:var(--surface);color:var(--fg);overflow:hidden}.cvfc>button{flex:1;min-width:0;display:flex;align-items:center;gap:10px;text-align:left}.cvfc:has(>button:hover){border-color:var(--accent-line,var(--accent))}.cvfc>a{flex:none;color:var(--muted)}.cvfc.off{color:var(--muted)}
.cvfn{flex:1;min-width:0;display:grid;gap:1px}.cvfn b,.cvfn small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.cvfn b{font-weight:500;font-size:13px}.cvfn small{font-size:12px;color:var(--muted)}
.cvfc.pic>button{flex-wrap:wrap}.cvfc.pic img{width:calc(100% + 34px);max-width:none;flex:none;margin-right:-34px;height:150px;object-fit:cover;border-radius:7px;background:var(--gray-soft)}.cvfc.pic>a{align-self:flex-end}.cvfc.pic>button{overflow:visible}
`;
export function mountCards({ API, LIVE, esc, ic, fileMark, uuid, toast, redraw }) {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(STYLE);
  document.adoptedStyleSheets.push(sheet);
  async function read(id) {
    known.set(id, {});
    try {
      const path = '/v1/library/' + id, [item, versions] = await Promise.all([API.get(path), API.get(path + '/versions?limit=100')]);
      const now = versions.items.find(v => v.id === item.current_version_id);
      known.set(id, { id, path: item.name, size: now?.size ?? null, updated_at: now?.created_at || item.updated_at });
    } catch (e) { known.set(id, { off: [403, 404].includes(e?.status) ? 'gone' : 'failed' }) }
    redraw();
  }
  const bytes = text => new Blob([text]).size;
  const inText = b => ({ name: b.language, text: b.text, row: { path: b.language, size: bytes(b.text) } });
  function html(b, at) {
    const inside = b.type === 'code', id = b.library_item_id;
    if (!inside && !uuid.test(id)) return '';
    if (!inside && !known.has(id)) void read(id);
    const f = inside ? inText(b).row : known.get(id), open = `data-chat="lib" data-at="${at}"`;
    if (f.off === 'gone') return `<div class="cvfc off">${fileMark('')}<span class="cvfn"><b>文件打不开</b><small>已删除，或只有发送的人能看</small></span></div>`;
    if (f.off) return `<div class="cvfc"><button type="button" ${open}>${fileMark('')}<span class="cvfn"><b>文件信息没有读到</b><small>点一下重试</small></span></button></div>`;
    if (!f.path) return `<div class="cvfc" aria-busy="true">${fileMark('')}<span class="cvfn"><b>正在读取…</b><small>&nbsp;</small></span></div>`;
    const kind = /\.([a-z0-9]{1,8})$/i.exec(f.path)?.[1].toUpperCase(), name = esc(f.path);
    const picture = !inside && PICTURE.test(f.path) && f.size <= PICTURE_BYTES;
    const href = inside ? 'data:text/plain;charset=utf-8,' + encodeURIComponent(b.text) : `/v1/library/${id}/content`;
    return `<div class="cvfc${picture ? ' pic' : ''}"><button type="button" ${open} title="预览 ${name}">${picture ? `<img src="${href}?inline=true" alt="" loading="lazy">` : ''}${fileMark(f.path)}<span class="cvfn"><b>${name}</b><small>${[kind, f.size === null ? '' : volume(f.size)].filter(Boolean).join(' · ')}</small></span></button><a class="iconbtn sm" href="${esc(href)}" download="${name}" aria-label="下载 ${name}" title="下载">${ic('download', 15)}</a></div>`;
  }
  function open(b) {
    if (b?.type === 'code') return LIVE.showFile(inText(b));
    const f = known.get(b?.library_item_id);
    if (!f || f.off) { if (b) void read(b.library_item_id); return redraw() }
    if (f.path) return LIVE.showFile({ row: f, name: f.path });
    toast('文件还在读取，请稍候');
  }
  // A picture the browser cannot draw leaves the plain card.
  document.addEventListener('error', e => { if (e.target.matches?.('.cvfc.pic img')) { e.target.closest('.cvfc').classList.remove('pic'); e.target.remove() } }, true);
  return { html, open };
}

export function mountFiles({ LIVE, API, files, room, extras, toast, uuid, input }) {
  function add(list, dirs, id) {
    const whole = list.filter((_, i) => !dirs[i]);
    if (whole.length < list.length) toast('文件夹不能直接附上，请先压缩，或附上里面的文件');
    else if (whole.length > MOST) toast(`一次最多附 ${MOST} 个文件，只附了前 ${MOST} 个`);
    for (const file of whole.slice(0, MOST)) void attach(id, file);
    if (whole.length && id === room()) input.focus();
  }
  async function attach(id, file) {
    const list = files.get(id) || files.set(id, []).get(id), item = { name: file.name, block: null, state: '读取中' };
    if (!file.size) return toast('「' + file.name + '」是空文件');
    if (file.size > FILE_BYTES) return toast('「' + file.name + '」超过 200 MB');
    list.push(item); if (id === room()) extras();
    try {
      // Bots read text: put it in the message. Anything else goes to the library as a file.
      if (TEXT_FILE.test(file.name) && file.size <= INLINE_BYTES) item.block = { type: 'code', language: shortName(file.name), text: (await file.text()).replaceAll('\0', '') };
      else {
        item.block = { type: 'attachment', library_item_id: await upload(file, part => { item.state = part; if (id === room()) extras() }) };
        known.set(item.block.library_item_id, { id: item.block.library_item_id, path: file.name, size: file.size, updated_at: new Date().toISOString() });
        toast('「' + file.name + '」已存入资料库。Bot 还读不了这类文件的内容，群里其他人也打不开');
      }
    } catch { const at = list.indexOf(item); if (at >= 0) list.splice(at, 1); toast('「' + file.name + '」没有传上去，请重试') }
    if (id === room()) extras();
  }
  async function upload(file, progress) {
    const made = await API.post('/v1/uploads', { scope_id: 'user:' + LIVE.uid, name: file.name, size: file.size });
    const path = '/v1/uploads/' + made.id;
    if (!uuid.test(made.id) || !(made.part_size > 0)) throw Error();
    for (let offset = 0, n = 1; offset < file.size; offset += made.part_size, n++) {
      const part = await fetch(path + '/parts/' + n, { method: 'PUT', credentials: 'same-origin', headers: { 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': await API.session() }, body: file.slice(offset, offset + made.part_size) });
      if (!part.ok) throw Error();
      progress(Math.floor(Math.min(1, (offset + made.part_size) / file.size) * 100) + '%');
    }
    const saved = await API.post(path + '/complete');
    if (!uuid.test(saved?.id)) throw Error();
    return saved.id;
  }
  return { add };
}
