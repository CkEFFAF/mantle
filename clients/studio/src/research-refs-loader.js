/* References between research objects load after the first screen (research-refs.js, 0019 §3). */
function liveRefs() {
  import('/studio/research-refs.js?v=__REFS_TAG__').then(m => m.mountRefs({S,LIVE,API,P,esc,ic,fileMark,uiState,toast,render,renderMain,openPanel,openPaper,
    scope:liveResearchScope,variant:liveResearchOpenVariant,research:() => researchCurrent,libraryFetch,researchDocumentText})).catch(() => {});
}
