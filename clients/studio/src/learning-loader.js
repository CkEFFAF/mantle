/* The learning bundle installs only when a visible learning panel or an explicit
 * research-to-learning action needs it. The classic shell retains the shared
 * renderer, authenticated API and docking state. */
const learningResearchPath='/v1/learning/research/';
const researchRevision=n=>Number.isSafeInteger(n) && n>0;

let learningRuntime, learningLoad, learningRefresh, learningRender, learningLoadFailed = false;
let learningLoadAttempt = 0;

const learningPanels = new Set([
  ...PGROUP.find(([group]) => group === '学习')[1], 'topics', 'review', 'cards',
]);

function hasVisibleLearning() {
  if (S.ws === 'learning' || learningPanels.has(S.fs)) return true;
  const layout = S.lay[S.ws];
  const max = S.maxG && findNode(layout, S.maxG)?.node;
  return grps(max || layout).some(group => learningPanels.has(group.act));
}

function loadLearning() {
  if (!learningLoad) {
    const path = '/studio/learning-surface-__LEARNING_TAG__.js';
    const attempt = learningLoadAttempt++;
    // Browsers can cache a failed module fetch for the lifetime of the page.
    learningLoad = import(attempt ? path + '?retry=' + attempt : path).then(({installLearning}) => {
      learningRuntime = installLearning({
        S, WS, CTX, SUGS, LEARN, LIVE, API, PANEL_EXTRA, BOTN, KEY,
        BOT, av, esc, ic, lk, uid, agentAt, render, renderMain, renderSide, openPanel, toast, uiState, uiAuto,
        syncDraftRoom, loadMessages, textOf, stepped, vModal, researchId, researchProjects,
        learningResearchPath, researchRevision, ent, goKey, answerFor, openAnswer,
        fillAns, renderAns, answerState,
      });
      ({ent, goKey, answerFor, openAnswer} = learningRuntime);
      return learningRuntime;
    }).catch(error => {
      learningLoad = null;
      throw error;
    });
  }
  return learningLoad;
}

function refreshLearning(runtime) {
  learningRefresh ??= runtime.liveLearning().finally(() => { learningRefresh = null });
  return learningRefresh;
}

async function activateLearning() {
  const runtime = await loadLearning();
  if (LIVE.spaces && !LEARN.on) await refreshLearning(runtime);
  return runtime;
}

const refreshDailyBeforeLearning = liveDaily;
liveDaily = async function (draw = render) {
  await refreshDailyBeforeLearning(draw);
  if (LIVE.spaces && learningRuntime && hasVisibleLearning()) {
    await refreshLearning(learningRuntime).catch(() => {});
  }
};

function requestLearning() {
  if (!learningLoadFailed && !learningRuntime) updateLearning();
}

function learnTop() {
  if (learningRuntime) return learningRuntime.learnTop();
  requestLearning();
  return '';
}

function learnNav() {
  return learningRuntime?.learnNav() || '';
}

const loadingLearning = uiState('loading','正在读取学习工作面…',{lines:5});
for (const panel of learningPanels) {
  PANEL_EXTRA[panel] = () => {
    requestLearning();
    if (!learningLoadFailed) return loadingLearning;
    return uiState('error','学习工作面加载失败',{action:'<button class="btn sm2" data-act="retryLearning">重试</button>'});
  };
}

function updateLearning() {
  if (learningRender || !hasVisibleLearning()) return;
  learningRender = activateLearning().catch(() => {
    learningLoadFailed = true;
  }).then(() => {
    if (hasVisibleLearning()) render();
  }).finally(() => { learningRender = null });
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-act="retryLearning"],[data-act="toLearn"]');
  if (!button) return;
  if (button.dataset.act === 'retryLearning') {
    learningLoadFailed = false;
    // The module may already be installed if only the first data read failed.
    if (learningRuntime) updateLearning();
    else requestLearning();
  } else if (!learningRuntime) {
    event.stopImmediatePropagation();
    void activateLearning().then(
      runtime => runtime.addPaperCard(button.dataset.id),
      () => toast('学习工作面加载失败，请重试')
    );
  }
}, true);
