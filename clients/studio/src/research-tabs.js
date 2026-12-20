/* m32 §6. A link selects a registered tab, never a project or a record.
 * Keep the receiver's own authenticated workspace data and permissions. */
async function copyLivePanelLink(pid) {
  if (!Object.hasOwn(PN,pid) || !Object.hasOwn(DOMAIN,S.ws)) return;
  try {
    const link = location.origin + location.pathname + '#' + S.ws + '/' + pid;
    await navigator.clipboard.writeText(link);
    toast('已复制面板链接');
  } catch {
    toast('复制失败，请检查剪贴板权限');
  }
}
function followLivePanelLink() {
  const match = /^#(?:(research|learning|daily|c-[a-z0-9-]{1,24})\/)?([a-z]+)$/.exec(location.hash);
  if (!LIVE.on || !match || !Object.hasOwn(PN,match[2])) return false;
  const [,space,pid] = match;
  if (space && !Object.hasOwn(WS,space)) return false;
  // Previously copied #panel links lacked the workspace. Prefer the catalog
  // group, e.g. #cal opens Daily even on a fresh start in Research.
  const group = PGROUP.find(([,panels])=>panels.includes(pid))?.[0];
  S.ws = space || Object.keys(WSG).find(key=>WSG[key]===group) || S.ws;
  S.fs = S.maxG = S.addMenu = null;
  document.getElementById('tabmenu')?.remove();
  openPanel(pid);
  return true;
}
function livePanelStart() {
  followLivePanelLink();
  window.addEventListener('hashchange',()=>{
    const previous = S.ws;
    if (!followLivePanelLink()) return;
    render();
    if (previous !== S.ws) void loadMessages(S.ws,S.conv[S.ws]);
  });
}

// The strip alone scrolls. Leave the tools in view and don't scroll the
// document or the editor when a split is resized or a tab is restored.
function revealActiveTab(strip) {
  const active = strip.querySelector('.gtab[aria-selected="true"]');
  if (!active || strip.scrollWidth <= strip.clientWidth) return;
  const tab = active.getBoundingClientRect(), view = strip.getBoundingClientRect();
  if (tab.left < view.left) strip.scrollLeft -= Math.ceil(view.left-tab.left);
  else if (tab.right > view.right) strip.scrollLeft += Math.ceil(tab.right-view.right);
}
const tabSizes = new ResizeObserver(entries=>{
  for (const entry of entries) revealActiveTab(entry.target);
});
function liveTabsReveal() {
  tabSizes.disconnect();
  for (const strip of document.querySelectorAll('#main .gtabstrip')) {
    revealActiveTab(strip);
    tabSizes.observe(strip);
  }
}
