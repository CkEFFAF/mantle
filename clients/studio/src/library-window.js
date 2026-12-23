/* One file of the library in a window of its own, over the settings: moved by its title bar, resized at the corner. */
let libraryWindow = null;
export function mountLibraryFile({ API, esc, ic, fileMark, uiState, movable }, { row, name }) {
  libraryWindow?.();
  const box = Object.assign(document.createElement('section'), { className: 'fpview libwin' });
  box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', name); box.tabIndex = -1;
  document.body.append(box);
  const url = '/v1/library/' + row.id + '/content', source = {
    address: (_, inline) => url + (inline ? '?inline=true' : ''),
    // An empty file has no range to ask for.
    text: most => fetch(url, { credentials: 'same-origin', headers: row.size ? { Range: `bytes=0-${Math.min(most, row.size) - 1}` } : {} }),
  };
  const viewer = fileViewer({ API, esc, ic, fileMark, uiState }, { view: () => box, device: () => '', source });
  const close = libraryWindow = () => { viewer.leave(); box.remove(); libraryWindow = null };
  box.addEventListener('click', e => {
    const b = e.target.closest('button,[data-fp-zoom]');
    if (b?.dataset.fp === 'close') close(); else if (b) viewer.click(b);
  });
  box.addEventListener('change', e => viewer.change(e.target));
  box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
  movable(box, 'header', () => {});
  box.style.left = Math.max(8, (innerWidth - box.offsetWidth) / 2) + 'px'; box.style.top = Math.max(8, (innerHeight - box.offsetHeight) / 2) + 'px';
  void viewer.open({ path: row.path, name, size: row.size, mtime: Date.parse(row.updated_at) / 1000 });
  box.focus({ preventScroll: true });
}
