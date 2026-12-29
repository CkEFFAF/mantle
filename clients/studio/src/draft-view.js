/* The paper draft as a page: what the check found in one fold, then the text set as Markdown with its formulas,
 * then the snapshots it uses; and the LaTeX export. Loaded by research-draft.js with the first draft opened. */
import { chatMarkdown } from '/studio/chat-markdown.js?v=__CHAT_MD_TAG__';
export function draftView({ esc, boardNumber, boardCurve, paint }) {
document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: '/studio/library-view.css?v=__KB_CSS__' }));
const markdown = chatMarkdown({ esc, mathReady: paint });
const draftNotes = {
  unsourced_number:'数字缺少来源', invalid_reference:'引用格式不正确', missing_reference:'未找到引用',
  unverified_test_metric:'测试集指标尚未核实', open_finding:'问题尚未解决',
  inconsistent_claim:'论文结论与证据不一致', unverified_claim:'论文结论尚未验证',
  stale_snapshot:'快照已过期', inconsistent_baseline:'基线对比条件不一致', missing_value:'快照含缺失值',
};
function draftSnapshot(state,snap) {
  const stale = state.check.materials.some(m=>m.id === snap.id && m.status === 'stale');
  const changes = state.diff.get(snap.id);
  const diff = changes === undefined ? '' : changes === null ? '正在读取差异…' : changes === false ? '差异读取失败' :
    changes.map(([metric,old,next,ref])=>`<div>${esc(metric)} · ${boardNumber(old)} → ${boardNumber(next)} · ${esc(ref || '')}</div>`).join('') || '暂无变化';
  const buttons = stale ? `<p class="dwarn"><button class="link" data-draft-diff="${snap.id}">查看差异</button>
    <button class="link" data-draft-update="${snap.id}" ${state.saving?'disabled':''}>更新快照</button></p>` : '';
  const details = snap.cells.map(c => `<tr><th scope="row">${esc(c.metric)}</th><td class="r num" title="${esc(c.citation || '无来源')}">${boardNumber(c.value)}</td>
    <td class="r small muted">${esc(c.citation || '无来源')}</td></tr>`).join('');
  return `<div class="dasset${stale?' stale':''}"><div class="darow"><b>${esc(snap.code)}</b><span>${snap.kind==='table'?'对比表':'指标图'} · v${esc(snap.version_no)}</span>
    <span class="rst ${stale?'warn':'ok'}">${stale?'已过期':'最新'}</span></div>${buttons}
    <div class="small muted" role="status">${diff}</div>${snap.kind==='figure'?boardCurve(snap.cells):''}
    <table class="ptab dtab"><thead><tr><th>指标</th><th class="r">数值</th><th class="r">来源</th></tr></thead><tbody>${details}</tbody></table></div>`;
}
// Plain text only. Neither source TeX commands nor pasted HTML are executable.
const draftTeXText = value => String(value).replace(/[\x00-\x1f\x7f]/g,' ').replace(/[\\{}%$#&_~^]/g,c=>({
  '\\':'\\textbackslash{}','~':'\\textasciitilde{}','^':'\\textasciicircum{}',
})[c] || '\\' + c);
function draftTeX(state) {
  const lines = ['% Mantle · '+draftTeXText(state.docs.get(state.id))];
  if (state.old) lines.push('% 已保存的文档版本，有未保存更新');
  for (const w of state.check.warnings) {
    lines.push('% ' + draftTeXText(w.code) + ' · ' + draftTeXText(draftNotes[w.reason] || '请核实此处引用'));
  }
  const cited = new Map([...state.snaps.values()].map(s=>[s.code,s]));
  for (const raw of state.text.split(/\r?\n/)) {
    // Where a number comes from is a comment in LaTeX, not a word of the paper.
    const from = [], line = raw.replace(/\s*\{\{(?:finding|claim|variant):([\w./-]+)\}\}/g,(_,code) => { from.push(code); return '' });
    const heading = /^(#{1,3})\s+(.+)/.exec(line);
    lines.push(heading ? '\\' + ['','section','subsection','subsubsection'][heading[1].length] +
      '{' + draftTeXText(heading[2]) + '}' : draftTeXText(line));
    for (const match of line.matchAll(/\{\{(?:table|figure):([TG]-\d+)\}\}/g)) {
      const snap = cited.get(match[1]);
      if (!snap) continue;
      cited.delete(match[1]);
      lines.push('\\begin{tabular}{llr}');
      for (const c of snap.cells) {
        const source = draftTeXText(c.citation || 'unavailable');
        lines.push(draftTeXText(c.metric)+' & '+source+' & '+boardNumber(c.value)+' \\\\ % '+source);
      }
      lines.push('\\end{tabular}');
    }
    if (from.length) lines.push('% 来源 ' + from.join(' '));
    lines.push('');
  }
  return lines.join('\n');
}
// One line per kind of remark. The lines of the text stand folded below it, each with the words it is about.
function draftRemarks(state) {
  const lines = state.text.split(/\r?\n/), kinds = new Map();
  for (const w of state.check.warnings) kinds.set(w.reason,[...(kinds.get(w.reason) || []),w]);
  return [...kinds].map(([reason,list]) => {
    const name = esc(draftNotes[reason] || '请核实此处引用'), rows = list.map(w => w.kind === 'text'
      ? `<li><span class="muted">第 ${esc(w.code)} 行</span> ${esc((lines[w.code - 1] || '').trim().slice(0,80))}</li>`
      : `<li>${esc(w.code)} · ${name}</li>`).join('');
    return list.length < 4 && list[0].kind !== 'text' ? `<ul class="drl">${rows}</ul>`
      : `<details class="drk"><summary>${name} · ${list.length}${list.length >= 100 ? '+' : ''} 处</summary><ul class="drl">${rows}</ul></details>`;
  }).join('');
}
const draftBody = text => markdown(text,new Map()).replace(/\{\{(?:table|figure|finding|claim|variant):([\w./-]+)\}\}/g,'<span class="tag2">$1</span>');
function draftPage(state) {
  const notes = draftRemarks(state);
  const heading = state.old ? '当前文档有未保存的更新，检查结果仅对应上次快照' :
    notes ? '投稿前检查 · 请核实以下项目' : '投稿前检查 · 未发现规则所列问题';
  const hint = state.check.warnings.some(w => w.reason === 'unsourced_number')
    ? '<p class="small muted">在数字所在的行写上出处即可，例如 {{finding:F-21}}。表格写一处就够，也可以写在紧挨着表格的那一行。</p>' : '';
  const ref = state.check.materials.filter(m=>!state.snaps.has(m.id)).map(m => `<span class="tag2">${esc(m.code)}</span>`).join('');
  return `<div class="dsec"><h3>${heading}</h3>${notes}${hint}<div class="lks">${ref}</div></div>
    <article class="dsec kbmd drbody">${draftBody(state.text) || '文档为空'}</article>
    ${[...state.snaps.values()].map(s=>draftSnapshot(state,s)).join('')}`;
}
return { draftPage, draftTeX };
}
