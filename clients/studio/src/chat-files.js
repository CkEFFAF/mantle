/* Files for a message: chosen, dropped on the chat or pasted. Text goes into the message, anything else to the library.
 * Loaded by group-chat.js with the first file. */
const TEXT_FILE = /\.(txt|md|markdown|csv|tsv|json|jsonl|ya?ml|toml|ini|xml|html?|css|jsx?|tsx?|mjs|py|ipynb|java|c|h|cc|cpp|hpp|rs|go|rb|php|sh|sql|tex|bib|log|diff|patch)$/i;
const INLINE_BYTES = 60000, FILE_BYTES = 200 * 1024 * 1024, MOST = 10;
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
      if (TEXT_FILE.test(file.name) && file.size <= INLINE_BYTES) item.block = { type: 'code', language: file.name.slice(0, 32), text: (await file.text()).replaceAll('\0', '') };
      else {
        item.block = { type: 'attachment', library_item_id: await upload(file, part => { item.state = part; if (id === room()) extras() }) };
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
