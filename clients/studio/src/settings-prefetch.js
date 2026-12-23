/* 设置页预加载：指针停在设置入口或左侧导航上 120 ms，就用 <link rel="modulepreload"> 预取该页的模块，
 * 点开时 import() 直接命中缓存。只取同源静态模块，不预取任何数据；省流量模式和慢网（2g）不预取。
 * 打开设置后，在空闲时再顺手预取最常用的两页（账号与设备、模型）。 */
const SETTINGS_CHUNKS = {
  account: '/studio/account-devices.js?v=__ACCOUNT_TAG__',
  models: '/studio/model-settings.js?v=__MODEL_SETTINGS_TAG__',
  library: '/studio/library-settings.js?v=__LIBRARY_TAG__',
  channels: '/studio/channels.js?v=__CHANNEL_TAG__',
  connectors: '/studio/connectors.js?v=__CONNECTOR_TAG__',
  memory: '/studio/memory-access.js?v=__MEMORY_TAG__',
  usage: '/studio/usage.js?v=__USAGE_TAG__',
  admin: '/studio/admin-settings.js?v=__ADMIN_TAG__',
};
const settingsPrefetched = new Set();
function settingsPrefetchAllowed() {
  const c = navigator.connection;
  return !(c && (c.saveData || /(^|-)2g$/.test(c.effectiveType || '')));
}
function prefetchSettings(section) {
  const href = SETTINGS_CHUNKS[section];
  if (!href || settingsPrefetched.has(href) || !LIVE.on || !settingsPrefetchAllowed()) return;
  settingsPrefetched.add(href);
  const link = document.createElement('link');
  link.rel = 'modulepreload';
  link.href = href;
  document.head.append(link);
}
{
  let hoverTimer = null;
  const target = e => e.target?.closest?.('[data-act="mOpen"][data-s]');
  const arm = e => {
    const t = target(e);
    if (!t) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => prefetchSettings(t.dataset.s), e.type === 'focusin' ? 0 : 120);
  };
  document.addEventListener('pointerover', arm, {passive: true});
  document.addEventListener('focusin', arm);
  document.addEventListener('pointerout', e => { if (target(e)) clearTimeout(hoverTimer) }, {passive: true});
  // 设置打开后空闲时预取常用页（只触发一次）
  let warmed = false;
  document.addEventListener('click', e => {
    if (warmed || !target(e)) return;
    warmed = true;
    const idle = window.requestIdleCallback || (f => setTimeout(f, 800));
    idle(() => { prefetchSettings('account'); prefetchSettings('models') });
  }, true);
}
/* 学习、论文模块：指针停在工作面或面板标签上时预取，点开即用。只取脚本，不读数据。 */
{
  const warm = href => {
    if (!LIVE.on || settingsPrefetched.has(href) || !settingsPrefetchAllowed()) return;
    settingsPrefetched.add(href);
    document.head.append(Object.assign(document.createElement('link'), {rel:'modulepreload', href}));
  };
  const chunk = el => el.dataset.ws === 'learning' || learningPanels.has(el.dataset.pid) ? '/studio/learning-surface-__LEARNING_TAG__.js' :
    ['paper','notes'].includes(el.dataset.pid) ? '/studio/papers.js?v=__PAPERS_TAG__' : '';
  const over = e => {
    const el = e.target?.closest?.('.ws-list [data-ws],.rail-ws[data-ws],.gtab[data-pid]'), href = el && chunk(el);
    if (href) warm(href);
  };
  document.addEventListener('pointerover', over, {passive:true});
  document.addEventListener('focusin', over);
  document.addEventListener('touchstart', over, {passive:true});
}

/* 设置导航上的计数：打开设置时读一次，没变就是 304。只用于提示，失败时不显示。 */
const settingsMarks = {uid:null, etag:'', at:0, data:null};
function settingsMark(key, scope) {
  const d = settingsMarks.uid === LIVE.uid && settingsMarks.data;
  if (!d) return '';
  const bad = (n, label) => n > 0 ? `<em class="bad" title="${label}" aria-label="${label}">${n}</em>` : '';
  if (key === 'models') return bad(d.model_accounts_invalid, `${d.model_accounts_invalid} 个模型账号失效`);
  if (key === 'channels' && scope === 'all') return bad(d.channels_failing, `${d.channels_failing} 个通道发送失败`);
  if (key === 'account' && d.devices_total) return `<em title="在线设备 / 全部设备" aria-label="${d.devices_total} 台设备，${d.devices_online} 台在线">${d.devices_online}/${d.devices_total}</em>`;
  if (key === 'usage' && scope === 'all' && d.usage_pct >= 80) return `<em class="bad" title="已用到上限的 ${d.usage_pct}%">${d.usage_pct}%</em>`;
  return '';
}
async function settingsMarksLoad() {
  const m = settingsMarks, uid = LIVE.uid;
  if (!LIVE.on || !uid || m.uid === uid && Date.now() - m.at < 60000) return;
  if (m.uid !== uid) Object.assign(m, {uid, etag:'', data:null});
  m.at = Date.now();
  try {
    const r = await fetch('/v1/settings/summary', {credentials:'same-origin', cache:'no-store', redirect:'error',
      headers:{Accept:'application/json', ...(m.etag ? {'If-None-Match':m.etag} : {})}});
    if (!r.ok) return;
    const data = await r.json();
    if (LIVE.uid !== uid || m.uid !== uid || !Number.isSafeInteger(data?.devices_total)) return;
    Object.assign(m, {data, etag:r.headers.get('ETag') || ''});
    for (const button of document.querySelectorAll('#mgmt .mgnav [data-act="mOpen"]')) {
      button.querySelector('em')?.remove();
      button.insertAdjacentHTML('beforeend', settingsMark(button.dataset.s, S.mg.ws));
    }
  } catch { /* 只是提示，下次打开再读 */ }
}
document.addEventListener('click', e => {
  if (e.target?.closest?.('[data-act="mOpen"]')) queueMicrotask(settingsMarksLoad);
});
