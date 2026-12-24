/* One file of the library in a window of its own: moved by its title bar, resized at the corner.
 * With `text` the file travelled inside a message or is the copy of a cited one, and there is nothing to fetch.
 * `find` marks the quoted words in it. */
let libraryWindow = null;
export function mountLibraryFile({ API, esc, ic, fileMark, uiState, movable }, { row, name, text, find }) {
  libraryWindow?.();
  const box = Object.assign(document.createElement('section'), { className: 'fpview libwin' });
  box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', name); box.tabIndex = -1;
  document.body.append(box);
  const url = '/v1/library/' + row.id + '/content', source = text !== undefined ? {
    // The page policy allows data: pictures but not blob: ones.
    address: () => `data:${/\.svg$/i.test(name) ? 'image/svg+xml' : 'text/plain'};charset=utf-8,` + encodeURIComponent(text),
    text: async () => new Response(text),
  } : {
    address: (_, inline) => url + (inline ? '?inline=true' : ''),
    // An empty file has no range to ask for.
    text: most => fetch(url, { credentials: 'same-origin', headers: row.size ? { Range: `bytes=0-${Math.min(most, row.size) - 1}` } : {} }),
  };
  const viewer = fileViewer({ API, esc, ic, fileMark, uiState }, { view: () => box, device: () => '', source });
  const close = libraryWindow = () => { viewer.leave(); box.remove(); libraryWindow = null; if (find) globalThis.CSS?.highlights?.delete('fr-now') };
  box.addEventListener('click', e => {
    const b = e.target.closest('button,[data-fp-zoom]');
    if (b?.dataset.fp === 'close') close(); else if (b) viewer.click(b);
  });
  box.addEventListener('change', e => viewer.change(e.target));
  box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
  movable(box, 'header', () => {});
  box.style.left = Math.max(8, (innerWidth - box.offsetWidth) / 2) + 'px'; box.style.top = Math.max(8, (innerHeight - box.offsetHeight) / 2) + 'px';
  void viewer.open({ path: row.path, name, size: row.size, mtime: Date.parse(row.updated_at) / 1000, ...(find ? { mode: 'source' } : {}) }).then(() => {
    const body = box.isConnected && find && box.querySelector('.fpbody'), code = body && body.querySelector('.fpcode code');
    if (!code) return;
    const words = strings(code), hit = locate(words.text, find), range = hit && rangeOf(words, hit[0], hit[1]);
    if (!range) return;
    body.scrollBy({ top: range.getBoundingClientRect().top - body.getBoundingClientRect().top - body.clientHeight / 3 });
    if (globalThis.Highlight && globalThis.CSS?.highlights) CSS.highlights.set('fr-now', new Highlight(range));
  });
  box.focus({ preventScroll: true });
}
