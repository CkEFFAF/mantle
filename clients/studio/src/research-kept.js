/* The service could not be reached or was busy: what is on screen may still be right. A refusal or an
 * answer that fails its checks is different, and what was shown must go. */
const passing = error => !!error?.offline || error?.status === 429 || error?.status >= 500;
/* What each research project's panels last showed, so returning to a project does not start from
 * blank panels. Every panel still reads its data again; ids and scopes stay checked as before. */
const researchKept = new Map();
function keepResearch(scope, panel, value) {
  if (!scope || !value) return;
  const row = researchKept.get(scope) || {};
  researchKept.delete(scope);
  researchKept.set(scope, Object.assign(row, {[panel]:value}));
  if (researchKept.size > 6) researchKept.delete(researchKept.keys().next().value);
}
const keptResearch = (scope, panel) => researchKept.get(scope)?.[panel];
