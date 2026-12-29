/* 科研周报（0027）：这里只管取哪个项目的哪一期，页面由 weekly-report.js 画，打开面板才加载。 */
let liveReportState = { scope: '', phase: 'idle', issues: [], report: null }, liveReportView = null;

function liveReportReset() {
  // A new object even for the same project: an older promise must never publish into a new visit.
  liveReportState = { scope: '', phase: 'idle', issues: [], report: null };
  liveReportPaint();
}

const liveReportCurrent = state => state === liveReportState && state.scope === liveResearchScope();

function liveReportLoad(scope) {
  if (scope !== liveResearchScope()) return;
  if (!scope) return liveReportReset();
  const old = liveReportState, same = old.scope === scope;
  if (same && ['loading', 'generating'].includes(old.phase)) return old.pending;
  return liveReportRequest(scope, same ? old.chosen : null, false);
}

// `chosen` is an issue the reader picked; without one it is the latest.
function liveReportRequest(scope, chosen, generate) {
  const prior = liveReportState.scope === scope ? liveReportState : null;
  const state = { scope, chosen, phase: generate ? 'generating' : 'loading', issues: prior?.issues || [],
    report: prior && (!chosen || prior.report?.id === chosen) ? prior.report : null };
  liveReportState = state;
  liveReportPaint();
  return state.pending = liveReportFetch(state, generate);
}

async function liveReportFetch(state, generate) {
  const at = '/v1/research/weekly', valid = r => r && r.scope_id === state.scope && r.parts && r.stats && Array.isArray(r.metrics);
  try {
    liveReportView ??= import('/studio/weekly-report.js?v=__WEEKLY_TAG__').then(m =>
      m.mountWeekly({ esc, ic, toast, variant: liveResearchOpenVariant })).catch(error => { liveReportView = null; throw error });
    const view = await liveReportView;
    const made = generate ? await API.post(at + '/write', { scope: state.scope }) : null;
    const issues = await API.get(at + '?' + new URLSearchParams({ scope: state.scope }));
    if (!liveReportCurrent(state)) return;
    if (!Array.isArray(issues)) throw new Error();
    const id = made?.id || (issues.some(i => i.id === state.chosen) ? state.chosen : issues[0]?.id);
    const report = made || (id ? await API.get(at + '/' + encodeURIComponent(id)) : null);
    if (!liveReportCurrent(state)) return;
    if (report && !valid(report)) throw new Error();
    Object.assign(state, { view, issues, report, phase: 'ready' });
    if (made) toast(made.started ? 'Bot 开始写了，写好一部分就显示一部分' : made.state === 'writing' ? 'Bot 正在写，不用重复叫' : '现在没有能写的 Bot，先按记录整理了一份');
  } catch (_) {
    if (!liveReportCurrent(state)) return;
    state.phase = generate ? 'generate-error' : 'load-error';
  }
  liveReportPaint();
}

function liveReportContent() {
  const scope = liveResearchScope(), current = scope && liveReportState.scope === scope;
  const { phase, report, issues, view } = current ? liveReportState : { phase: 'idle', report: null, issues: [] };
  const busy = !!scope && ['idle', 'loading', 'generating'].includes(phase), ready = phase === 'ready';
  const message = !scope ? '请先选择科研项目。' : busy ? (phase === 'generating' ? '正在叫 Bot 写周报…' : '正在读取周报…') :
    phase === 'load-error' ? '周报读取失败，请重试。' : phase === 'generate-error' ? '没有确认开始，请先刷新查看。' : report ? '' : '还没有周报。';
  const day = t => new Date(t).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' });
  const write = `<button type="button" class="btn sm2${report ? '' : ' primary'}" data-report-generate${ready && report?.state !== 'writing' ? '' : ' disabled'}>${report ? '现在汇总' : '叫 Bot 写周报'}</button>`;
  return `<div class="qhead" style="padding:0"><b>周报</b>
      ${issues.length ? `<select class="chip laysel" aria-label="哪一期" data-report-issue>${issues.map(i => `<option value="${esc(i.id)}"${i.id === report?.id ? ' selected' : ''}>${day(i.period_start)} – ${day(i.period_end)}</option>`).join('')}</select>` : ''}
      <span style="margin-left:auto;display:flex;flex-wrap:wrap;gap:6px">
      <button type="button" class="btn sm2" data-report-refresh${!scope || busy ? ' disabled' : ''}>${phase === 'load-error' ? '重试' : '刷新'}</button>${report ? write : ''}
      <button type="button" class="btn sm2" data-report-copy${report ? '' : ' disabled'}>${ic('copy',14)}复制 Markdown</button>
      <button type="button" class="btn sm2" data-report-send${report ? '' : ' disabled'}>${ic('chat',14)}发到群聊</button></span>
    </div>
    ${message && !(busy && report) ? `<div class="rep">${uiState(phase.endsWith('error') ? 'error' : busy ? 'loading' : scope ? 'empty' : 'pick', message, {icon:'file', lines:5, compact:!!report, ...(ready && !report ? {hint:'几个 Bot 分工挑出这周的重点实验、发现和论文进展，画成一页。时间在「设置 › 科研 › 自动化程度」里改。', action:write} : {})})}</div>` : ''}
    ${report ? view?.page(report) || '' : ''}`;
}

function liveReportPanel() { return '<div class="bwrap" data-live-report>' + liveReportContent() + '</div>' }

function liveReportPaint() {
  for (const host of document.querySelectorAll('[data-live-report]')) {
    const open = [...host.querySelectorAll('details[open]')].map(d => d.dataset.fold);
    host.innerHTML = liveReportContent();
    for (const d of host.querySelectorAll('details')) if (open.includes(d.dataset.fold)) d.open = true;
    liveReportBindHost(host);
  }
}

function liveReportBindHost(host) {
  const scope = liveResearchScope(), state = liveReportState, valid = () => scope && liveReportCurrent(state);
  const on = (name, event, run) => { const el = host.querySelector('[data-report-' + name + ']'); if (el) el[event] = e => { if (valid()) return run(e) } };
  on('issue', 'onchange', e => liveReportRequest(scope, e.target.value, false));
  on('refresh', 'onclick', () => liveReportLoad(scope));
  on('generate', 'onclick', () => { if (state.phase === 'ready') return liveReportRequest(scope, null, true) });
  // The text goes into the group's input box: the owner reads it once more and sends it.
  on('send', 'onclick', () => {
    if (!state.report) return;
    sideGo(S.ws, 'g');
    const input = document.getElementById('ask');
    input.value = state.report.markdown.slice(0, 8000); input.dispatchEvent(new Event('input', {bubbles:true})); input.focus();
    toast('已放进群聊输入框，确认后发送');
  });
  on('copy', 'onclick', async () => {
    if (!state.report) return;
    try { await navigator.clipboard.writeText(state.report.markdown); if (valid()) toast('已复制周报 Markdown') }
    catch (_) { if (valid()) toast('复制失败，请允许剪贴板访问后重试') }
  });
  state.view?.bind?.(host, state.report);
}

function liveReportBind() {
  const hosts = document.querySelectorAll('[data-live-report]');
  if (!hosts.length) return;
  const scope = liveResearchScope();
  if (scope && scope !== liveReportState.scope) return void liveReportLoad(scope);
  for (const host of hosts) liveReportBindHost(host);
}
