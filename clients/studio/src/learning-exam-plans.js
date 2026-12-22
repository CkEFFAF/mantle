// L-11. Recurring exams. The server keeps the calendar and says when one waits; the user starts it.
const examPlansUrl='/v1/learning/exam/plans';
const examPlanNames={quiz:'定期小测',monthly:'月度综合',sprint:'考前冲刺'};
const examWeekdays=['周一','周二','周三','周四','周五','周六','周日'];
function examPlansCheck(rows) {
  if (!Array.isArray(rows) || !rows.every(p=>readerId(p?.id) && Object.hasOwn(examPlanNames,p.kind) &&
      typeof p.enabled==='boolean' && validReaderVersion(p.version) && /^\d\d:\d\d$/.test(p.at_time))) throw Error();
  return rows;
}
// A plan that cannot be read must not close the whole exam centre.
async function examPlansRead() {
  try { return examPlansCheck(await API.get(examPlansUrl)) }
  catch (e) { if (e.status===401) throw e; return null }
}
function examPlanForm(m,kind) {
  const p=m.plans?.find(p=>p.kind===kind);
  return m.planForms[kind]??={enabled:p?.enabled??true,at:p?.at_time||'20:00',minutes:p?.minutes||10,
    weekday:p?(p.weekday??'daily'):6,book:p?.book_id||m.bookId,date:p?.target_date||''};
}
const examPlanWhen=at=>new Date(at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',weekday:'short',hour:'2-digit',minute:'2-digit'});
function examPlanCard(m,kind,note,now) {
  const p=m.plans?.find(p=>p.kind===kind), f=examPlanForm(m,kind), due=p?.enabled && p.due_at;
  const field=(name,control)=>`<label class="exf small">${name} ${control}</label>`;
  const options=(rows,value)=>rows.map(([k,label])=>`<option value="${esc(k)}" ${String(k)===String(value)?'selected':''}>${esc(label)}</option>`).join('');
  const attr=key=>`data-plan-kind="${kind}" data-plan-field="${key}"`;
  const status=due?`有 ${p.due_count} 题在等你`:!p?'还没有安排':!p.enabled?'已关闭':p.next_due_at?'下次 '+examPlanWhen(p.next_due_at):'已结束';
  return `<div class="pcard ${due?'due':''}"><b>${examPlanNames[kind]}</b><span class="small muted">${note}</span>
    <span class="small" role="status">${esc(status)}</span>
    ${due || p?.enabled && kind==='sprint'?examBtn('planStart',due?'开始':'现在就做',p.id,due?'btn primary sm2':'btn sm2'):now}
    <details ${f.open?'open':''} data-plan-open="${kind}"><summary class="small">${p?'修改安排':'设置安排'}</summary>
      ${kind==='quiz'?field('频率',`<select class="chip" ${attr('weekday')}>${options([['daily','每天'],...examWeekdays.map((d,i)=>[i,'每'+d])],f.weekday)}</select>`):''}
      ${kind==='sprint'?field('教材',`<select class="chip" style="max-width:100%" ${attr('book')}>${options(examBooks().map(b=>[b.id,b.title]),f.book)}</select>`)+
        field('考试日期',`<input type="date" class="field" style="width:auto" ${attr('date')} value="${esc(f.date)}">`):''}
      ${field('时间',`<input type="time" class="field" style="width:auto" ${attr('at')} value="${esc(f.at)}">`)}
      ${kind==='monthly'?'':field('时长',`<select class="chip" ${attr('minutes')}>${options([[5,'5 分钟 · 4 题'],[10,'10 分钟 · 6 题'],[20,'20 分钟 · 12 题']],f.minutes)}</select>`)}
      <label class="chk"><input type="checkbox" ${attr('enabled')} ${f.enabled?'checked':''}>到时提醒我</label>
      ${examBtn('plan','保存安排',kind,'btn sm2')}</details></div>`;
}
function examPeriodic(m) {
  const previous=m.history.filter(s=>(s.kind==='periodic' || s.config?.plan) && s.state==='finished');
  const empty=!m.questions.length;
  const cards=m.plans?`<div class="pcards">
    ${examPlanCard(m,'quiz','从所有教材里抽到期的知识点',examBtn('periodic','本书现在就做','','btn sm2',empty))}
    ${examPlanCard(m,'monthly','每月 1 日 · 跨教材 16 题，最后一题是案例',examBtn('monthly','本书现在就做','','btn sm2',empty))}
    ${examPlanCard(m,'sprint','考前每天一次小测，考前 2 天一次综合','')}</div>`:
    `<div class="pcards"><div class="pcard"><b>本书小测</b>${examBtn('periodic','现在就做','','btn primary sm2',empty)}</div>
    <div class="pcard"><b>月度综合</b>${examBtn('monthly','开始综合考核','','btn sm2',empty)}</div></div>
    <p class="small muted" role="alert">定期安排读取失败，请刷新。</p>`;
  return `<div class="exset">${cards}
    <p class="small muted">到时会在通知里提醒，由你来开始，不会自动开考。没有到期的知识点时，当天的小测会跳过。</p>
    <details><summary class="small">只安排一次</summary><div class="exf"><input type="datetime-local" class="field" style="width:auto;max-width:100%" aria-label="考核时间" data-ex-field="when" value="${esc(m.when||'')}">
    <select class="chip" aria-label="时长" data-ex-field="minutes">${[5,10,20].map(n=>`<option value="${n}" ${n===(m.minutes||10)?'selected':''}>${n} 分钟</option>`).join('')}</select>
    ${examBtn('schedule','加入日历')}</div><p class="small muted">在个人日历里创建一次学习日程。到时请手动开始考核。</p></details>
    ${previous.length?`<b class="small">最近得分</b>`+examBars(Object.fromEntries(previous.slice(0,6).map(s=>[s.id,[s.score,1]])),id=>examDay(previous.find(s=>s.id===id).finished_at)):''}</div>`;
}
async function examPlanSave(m,kind,valid) {
  const f=examPlanForm(m,kind), p=m.plans?.find(p=>p.kind===kind);
  if (!/^\d\d:\d\d$/.test(f.at)) { m.error='请填写时间'; return }
  if (kind==='sprint' && !/^\d{4}-\d\d-\d\d$/.test(f.date)) { m.error='请选择考试日期'; return }
  const body={enabled:f.enabled,at_time:f.at,time_zone:Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC',minutes:+f.minutes};
  if (kind==='quiz' && f.weekday!=='daily') body.weekday=+f.weekday;
  if (kind==='sprint') Object.assign(body,{book_id:f.book,target_date:f.date});
  if (p) body.version=p.version;
  let saved;
  try { [saved]=examPlansCheck([await API.req('PUT',examPlansUrl+'/'+kind,body)]) }
  catch (e) {
    if (e.status!==422) throw e;
    m.error=kind==='sprint'?'考试日期需要在明天到一年之内':'请核对安排后重试'; return;
  }
  await learningOwner(m.owner);
  if (!valid()) return;
  if (saved.kind!==kind) throw Error();
  m.plans=[...m.plans.filter(p=>p.kind!==kind),saved];
  delete m.planForms[kind];
  m.notice=saved.enabled?'已安排，下次 '+(saved.next_due_at?examPlanWhen(saved.next_due_at):'—'):'已关闭提醒';
}
function onExamPlanField(e) {
  const key=e.target.dataset?.planField, m=liveExam;
  if (!key || !examCurrent(m) || !e.target.closest('[data-live-exam]')) return;
  examPlanForm(m,e.target.dataset.planKind)[key]=key==='enabled'?e.target.checked:e.target.value;
}
document.addEventListener('input',onExamPlanField);
document.addEventListener('change',onExamPlanField);
document.addEventListener('toggle',e=>{
  const kind=e.target.dataset?.planOpen, draft=e.target.dataset?.examDraft;
  // Remembered with the draft: a redraw must not close what is being read.
  const row=draft && liveExam?.drafts?.find(q=>q.id===draft);
  if (row) row.open=e.target.open;
  if (kind && examCurrent(liveExam)) examPlanForm(liveExam,kind).open=e.target.open;
},true);
