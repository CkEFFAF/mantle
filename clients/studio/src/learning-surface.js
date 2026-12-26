/* Install the frozen learning panels and their live services together, sharing
 * only the shell interfaces used by the existing prototype. */
export function installLearning(shell) {
const {
  S, WS, SUGS, CTX, LEARN, LIVE, API, PANEL_EXTRA, BOTN, KEY,
  BOT, av, esc, ic, lk, uid, agentAt, render, renderMain, renderSide, openPanel, toast, uiState, uiAuto,
  syncDraftRoom, loadMessages, textOf, stepped, vModal, researchId, researchProjects,
  learningResearchPath, researchRevision, fillAns, renderAns, answerState,
} = shell;
let {ent, goKey, answerFor, openAnswer} = shell;

/*@LEARNING@*/

return {
  ent, goKey, answerFor, openAnswer, learnTop, learnNav, liveLearning, addPaperCard,
  canQueryChapters: () => LEARN.on && !DUTY.failed,
  bookForChapter: item => DUTY.books.find(b => b.id === item.book_id && COURSES[b.space_id]?._real),
  learningOwner,
  openLiveBook,
};
}
