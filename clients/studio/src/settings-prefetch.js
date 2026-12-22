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
