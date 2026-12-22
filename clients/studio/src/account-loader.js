// Settings v2 installs its prototype renderers on demand. Keep the live account
// renderer independent of their installation order, including on a cold deep link.
const accountView = {};
window.addEventListener('pagehide', () => accountView.detachPairing?.());
function liveAccountSection() {
  const heading = mgH('账号与设备', '登录方式、已配对的设备和你的数据。');
  if (!LIVE.on) return heading + '<p class="small muted ldg" role="status">正在读取账号…</p>';
  if (accountView.account) return accountView.account();
  const owner = LIVE.uid;
  queueMicrotask(async () => {
    const host = document.querySelector('#mgmt [data-load-account]');
    const current = () => host?.isConnected && S.mg.s === 'account' && LIVE.uid === owner;
    if (!current()) return;
    try {
      const { installAccountDevices } = await import('/studio/account-devices.js?v=__ACCOUNT_TAG__');
      if (!current()) return;
      installAccountDevices({
        S, SEC: accountView, LIVE, mgH, sgroup, srow, ic, esc, renderMgmt,
        liveGpuBind, gpuDisplay, API, stepUp, toast,
        bots: () => LIVE.bots || [],
      });
      renderMgmt();
    } catch {
      if (current()) host.textContent = '设备面板加载失败，请重新打开设置。';
    }
  });
  return heading + '<p class="small muted ldg" role="status" data-load-account>正在读取设备…</p>';
}
