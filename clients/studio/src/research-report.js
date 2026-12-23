/* Studio 真实科研周报。服务端按账户时区选择日历周，客户端不推断日期。 */
let liveReportState = { scope: '', period: 'this', phase: 'idle', report: null };

function liveReportReset() {
  // Replace the object even when returning to the same project. Older promises
  // must never publish a result into a new visit to that project.
  liveReportState = { scope: '', period: 'this', phase: 'idle', report: null };
  liveReportPaint();
}

function liveReportCurrent(state) {
  return state === liveReportState && state.scope === liveResearchScope();
}

async function liveReportLoad(scope) {
  if (scope !== liveResearchScope()) return;
  if (!scope) { liveReportReset(); return }
  const same = scope === liveReportState.scope;
  if (same && ['loading', 'generating'].includes(liveReportState.phase)) return liveReportState.pending;
  await liveReportRequest(scope, same ? liveReportState.period : 'this', false);
}

function liveReportRequest(scope, period, generate) {
  if (!scope || scope !== liveResearchScope() || !['this', 'last'].includes(period)) return;
  // The same week's report stays readable while it is read again.
  const prior = liveReportState.scope === scope && liveReportState.period === period ? liveReportState.report : null;
  const state = { scope, period, phase: generate ? 'generating' : 'loading', report: prior };
  liveReportState = state;
  liveReportPaint();
  state.pending = liveReportFetch(state, generate);
  return state.pending;
}

async function liveReportFetch(state, generate) {
  const { scope, period } = state;
  try {
    const path = '/v1/research/reports';
    const rows = generate
      ? [await API.post(path + '/generate', { scope, period })]
      : await API.get(path + '?' + new URLSearchParams({ scope, period }));
    if (!liveReportCurrent(state)) return;
    if (!Array.isArray(rows) || rows.length > 1) throw new Error();
    const report = rows[0];
    if (rows.length && (!report || report.scope_id !== scope ||
        typeof report.body !== 'string' || !report.body.trim() ||
        !(Date.parse(report.period_start) < Date.parse(report.period_end)) ||
        !Number.isInteger(report.template_version) || report.template_version < 1)) {
      throw new Error();
    }
    state.report = report || null;
    state.phase = 'ready';
  } catch (_) {
    if (!liveReportCurrent(state)) return;
    state.phase = generate ? 'generate-error' : 'load-error';
  }
  liveReportPaint();
}

// Template v2 only emits headings, short paragraphs and lists. Decode the
// server's Markdown escapes as plain text; never interpret HTML or active links.
function liveReportText(line) {
  return esc(line.replace(/\\([\\|*_\x60\[\]~{}])/g, '$1')
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&'));
}

function liveReportSections(body) {
  const html = [];
  let list = '', section = false;
  function endList() {
    if (list) html.push('</' + list + '>');
    list = '';
  }
  for (const line of body.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const item = /^(?:- |(\d+)\. )(.+)$/.exec(line);
    if (item) {
      const type = item[1] ? 'ol' : 'ul';
      if (list !== type) {
        endList();
        html.push('<' + type + '>');
        list = type;
      }
      html.push('<li>' + liveReportText(item[2]) + '</li>');
      continue;
    }
    endList();
    if (line.startsWith('## ')) {
      if (section) html.push('</section>');
      section = true;
      html.push('<section><h3>' + liveReportText(line.slice(3)) + '</h3>');
    } else if (line.startsWith('# ')) {
      html.push('<b>' + liveReportText(line.slice(2)) + '</b>');
    } else {
      html.push('<span class="small muted">' + liveReportText(line) + '</span>');
    }
  }
  endList();
  if (section) html.push('</section>');
  return html.join('');
}

function liveReportContent() {
  const scope = liveResearchScope();
  const state = liveReportState;
  const current = scope && state.scope === scope;
  const report = current ? state.report : null;
  const phase = current ? state.phase : 'idle';
  const period = current ? state.period : 'this';
  const busy = scope && ['idle', 'loading', 'generating'].includes(phase);
  let message = '';
  if (!scope) message = '请先选择科研项目。';
  else if (busy) message = phase === 'generating' ? '正在生成周报…' : '正在读取周报…';
  else if (phase === 'load-error') message = '周报读取失败，请重试。';
  else if (phase === 'generate-error') message = '周报生成未确认，请先刷新查看。';
  else if (!report) message = (period === 'last' ? '上周' : '本周') + '尚未生成周报。';
  const canGenerate = phase === 'ready';
  const actions = `<span style="margin-left:auto;display:flex;flex-wrap:wrap;gap:6px">
    <button type="button" class="btn sm2" data-report-refresh${!scope || busy ? ' disabled' : ''}>${phase === 'load-error' ? '重试' : '刷新'}</button>
    ${report ? `<button type="button" class="btn sm2" data-report-generate${canGenerate ? '' : ' disabled'}>重新生成</button>` : ''}
    <button type="button" class="btn sm2" data-report-copy${report ? '' : ' disabled'}>${ic('copy',14)}复制 Markdown</button>
    <button type="button" class="btn sm2" data-report-send${report ? '' : ' disabled'}>${ic('chat',14)}发到群聊</button></span>`;
  return `<div class="qhead" style="padding:0"><b>周报</b>
      <select class="chip laysel" aria-label="周报周期" data-report-period${scope ? '' : ' disabled'}>
        <option value="this"${period === 'this' ? ' selected' : ''}>本周</option>
        <option value="last"${period === 'last' ? ' selected' : ''}>上周</option>
      </select>
      <span class="small muted">${report ? '模板 v' + report.template_version : '按档案生成'} · 不调用模型</span>
      ${actions}
    </div>
    <div class="rep" style="overflow-wrap:anywhere" aria-busy="${!!busy}">
      ${message ? uiState(phase.endsWith('error') ? 'error' : busy ? 'loading' : scope ? 'empty' : 'pick', message, {icon:'file', lines:5, compact:!!report, ...(scope && !report && !busy && !phase.endsWith('error') ? {hint:'汇总这段时间的实验结果、结论和下周安排，全部取自实验档案。', action:`<button type="button" class="btn primary sm2" data-report-generate${canGenerate ? '' : ' disabled'}>生成周报</button>`} : {})}) : ''}${report ? liveReportSections(report.body) : ''}
    </div>`;
}

function liveReportPanel() {
  return '<div class="bwrap" data-live-report>' + liveReportContent() + '</div>';
}

function liveReportPaint() {
  for (const host of document.querySelectorAll('[data-live-report]')) {
    const keepPeriod = document.activeElement === host.querySelector('[data-report-period]');
    host.innerHTML = liveReportContent();
    liveReportBindHost(host);
    if (keepPeriod) host.querySelector('[data-report-period]').focus({ preventScroll: true });
  }
}

function liveReportBindHost(host) {
  const scope = liveResearchScope(), state = liveReportState;
  const valid = () => scope && liveReportCurrent(state);
  host.querySelector('[data-report-period]').onchange = event => {
    if (valid()) return liveReportRequest(scope, event.target.value, false);
  };
  host.querySelector('[data-report-refresh]').onclick = () => {
    if (valid()) return liveReportLoad(scope);
  };
  const generate = host.querySelector('[data-report-generate]');
  if (generate) generate.onclick = () => {
    if (valid() && state.phase === 'ready') return liveReportRequest(scope, state.period, true);
  };
  // The text goes into the group's input box: the owner reads it once more and sends it.
  host.querySelector('[data-report-send]').onclick = () => {
    if (!valid() || !state.report) return;
    sideGo(S.ws, 'g');
    const input = document.getElementById('ask');
    input.value = state.report.body.slice(0, 8000); input.dispatchEvent(new Event('input', {bubbles:true})); input.focus();
    toast('已放进群聊输入框，确认后发送');
  };
  host.querySelector('[data-report-copy]').onclick = async () => {
    if (!valid() || !state.report) return;
    try {
      await navigator.clipboard.writeText(state.report.body);
      if (valid()) toast('已复制周报 Markdown');
    } catch (_) {
      if (valid()) toast('复制失败，请允许剪贴板访问后重试');
    }
  };
}

function liveReportBind() {
  const hosts = document.querySelectorAll('[data-live-report]');
  if (!hosts.length) return;
  const scope = liveResearchScope();
  if (scope && scope !== liveReportState.scope) {
    void liveReportLoad(scope);
    return;
  }
  for (const host of hosts) liveReportBindHost(host);
}
