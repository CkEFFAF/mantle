/* What a settings page last showed (0014 UX-03). Memory only: account data never reaches
 * localStorage or IndexedDB, and all of it goes with a sign-out, another account or the page itself.
 * Rows are kept as text, so a page that edits its copy cannot change the cached one. */
const settingsCache = (() => {
  const TTL = 60000, rows = new Map();
  const get = key => { const r = rows.get(key); return r ? {value:JSON.parse(r.text), at:r.at, fresh:!r.old && Date.now() - r.at < TTL} : null };
  const set = (key, value) => void rows.set(key, {text:JSON.stringify(value), at:Date.now(), old:false});
  const drop = (prefix = '') => { if (!prefix) researchKept.clear(); for (const key of [...rows.keys()]) if (key.startsWith(prefix)) rows.delete(key) };
  // After any change on the server the old copy may still be shown first, but is always read again.
  const expire = () => { for (const r of rows.values()) r.old = true };
  const ago = at => { const m = Math.floor((Date.now() - at) / 60000); return m < 1 ? '刚刚' : m < 60 ? m + ' 分钟前' : hhmm(new Date(at).toISOString()) };
  function note(state, at) {
    const el = document.querySelector('#mgmt [data-cache-note]');
    if (!el) return;
    el.textContent = state === 'loading' ? '正在更新…' : state === 'failed' ? '更新失败 · 显示的是' + ago(at) + '的内容' : '更新于 ' + ago(at);
    el.classList.toggle('bad', state === 'failed');
  }
  /* First the last known value, then the current one. `force` (a refresh, or after a write) shows
   * nothing old and reports a failure to the caller; with `lock` the page waits, untouchable. `always` reads again even within a
   * minute: approvals must not wait for a cached list to age. */
  async function swr(key, load, paint, {force = false, always = false, lock = false, root = null, active = () => true, verify = null} = {}) {
    const hit = force ? null : get(key);
    let shown = '';
    if (hit) try { paint(hit.value, {stale:true, at:hit.at}); shown = JSON.stringify(hit.value) } catch { rows.delete(key) }
    if (shown && hit.fresh && !always) { note('ok', hit.at); if (verify) await verify().catch(() => {}); return }
    if (shown) note('loading');
    if (force && lock) { root.inert = true; root.setAttribute('aria-busy', 'true') }
    // A choice made on the old copy stays on screen even after the field loses focus.
    let edited = false;
    const touch = () => { edited = true };
    if (shown) for (const kind of ['input', 'change']) root?.addEventListener(kind, touch);
    try {
      const value = await load(), text = JSON.stringify(value);
      if (!active()) return;
      // Do not redraw what is already right, nor a form that is being filled in.
      const typing = shown && root?.contains(document.activeElement) && document.activeElement.matches('input,select,textarea');
      if (text !== shown && !typing && !edited) paint(value, {stale:false, at:Date.now()});
      set(key, value);
      note('ok', Date.now());
    } catch (error) {
      if (!shown || !passing(error)) throw error;
      if (active()) note('failed', hit.at);
    } finally {
      for (const kind of ['input', 'change']) root?.removeEventListener(kind, touch);
      if (lock) { root.inert = false; root.removeAttribute('aria-busy') }
    }
  }
  const section = (uid, name, ws) => {
    const at = [uid, name, ws].join(':') + ':';
    return {has:key => rows.has(at + key), swr:(key, load, paint, opt) => swr(at + key, load, paint, opt), drop:() => drop(at), expire};
  };
  window.addEventListener('pagehide', () => drop());
  return {get, set, drop, expire, swr, section};
})();
