// The live mount wins even if Settings v2 replaces SEC.models after startup.
const modelSettings = {};
window.addEventListener('pagehide', () => modelSettings.detach?.());
function liveModelsSection() {
  const owner = LIVE.uid;
  if (LIVE.on && owner) queueMicrotask(async () => {
    const root = document.querySelector('#mgmt [data-live-models]');
    const active = () => root?.isConnected && LIVE.on && LIVE.uid === owner && S.mg.s === 'models';
    if (!active() || root.dataset.started) return;
    root.dataset.started = '1';
    try {
      const [{ mountModels }] = await Promise.all([import('/studio/model-settings.js?v=__MODEL_SETTINGS_TAG__'), settingsCss()]);
      if (!active()) return;
      const detach = mountModels({cache:settingsCache.section(owner,'models','all'), root, owner, active, live:LIVE, mgH, av, ic, esc, stepUp});
      modelSettings.detach = () => { detach(); modelSettings.detach = null };
    } catch {
      if (active()) root.textContent = '模型设置加载失败，请重新打开。';
    }
  });
  return '<div data-live-models>' + waitPage('模型','供应商、模型和各项工作用哪个模型。','cards','正在读取模型配置…') + '</div>';
}
