/* Papers load on demand (0013 §6, m33 §4.2). The shell only knows the panel's name; the reader and
 * its formula renderer arrive when a paper or reading-notes panel is first shown. */
let paperRuntime = null, paperLoad = null, paperFailed = false, paperTry = 0;
function loadPapers() {
  return paperLoad ??= import('/studio/papers.js?v=__PAPERS_TAG__' + (paperTry++ ? '&retry=' + paperTry : ''))
    .then(m => {
      paperRuntime = m.installPapers({
        S, LIVE, API, esc, ic, uiState, toast, render, renderMain, openPanel, load, save,
        fileMark, projects: researchProjects, project: liveResearchScope, isId: researchId,
      });
      return paperRuntime;
    }).catch(e => { paperLoad = null; paperFailed = true; throw e });
}
const paperBoot = uiState('loading', '正在打开阅读器…', {lines:5});
for (const id of ['paper', 'notes'])
  PANEL_EXTRA[id] = () => `<div data-papers="${id}">${paperRuntime ? '' : paperFailed ?
    uiState('error', '阅读器加载失败', {action:'<button class="btn sm2" data-act="papersRetry">重试</button>'}) : paperBoot}</div>`;
function bindPapers() {
  const slots = document.querySelectorAll('[data-papers]');
  if (!LIVE.on || !slots.length || paperFailed) return;
  if (paperRuntime) slots.forEach(el => paperRuntime.mount(el));
  else void loadPapers().then(bindPapers, () => { paperFailed = true; renderMain() });
}
const paperMainBase = renderMain;
renderMain = function () { paperMainBase(); bindPapers() };
function openPaper(id, anchor) {
  if (S.ws !== 'learning') S.ws = 'research';
  openPanel('paper'); render();
  void loadPapers().then(r => r.open(id, anchor), () => {});
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act="papersRetry"],[data-paper-open]');
  if (!b) return;
  if (b.dataset.act) { paperFailed = false; renderMain() }
  else openPaper(b.dataset.paperOpen, b.dataset.anchor);
});
