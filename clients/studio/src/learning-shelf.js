// The shelf of an account: plans still being made, what one can do with a book, and the books put away.
const PLAN_LIVE = new Set(['queued', 'running', 'waiting']);
const planSpan = at => { const m = Math.max(0, Math.floor((Date.now() - Date.parse(at)) / 6e4)); return m < 1 ? '刚开始' : m < 60 ? `已用 ${m} 分` : `已用 ${Math.floor(m / 60)} 小时 ${m % 60} 分` };
const planSays = p => p.status === 'running' ? (p.web ? '在搜索、阅读、拟大纲' : '在拟大纲') : p.status === 'waiting' ? '在等设备上线' : p.status === 'queued' ? '排队中' : p.status === 'done' ? '方案做好了，等你看' : '这次没有做成';
const planSign = list => list.map(p => p.id + p.status).join();
async function readPlans() {
  const found = await API.get('/v1/learning/plans/open').catch(() => null);
  return Array.isArray(found) ? found.filter(p => readerId(p.id)) : DUTY.plans;
}
function shelfPlans() {
  if (!DUTY.plans.length) return '';
  return `<ul class="shplans" aria-label="学习方案">${DUTY.plans.map(p => {
    const live = PLAN_LIVE.has(p.status), who = dutyBot(p.bot_id)?.name || 'Bot';
    return `<li class="${live ? 'run' : p.status === 'done' ? 'ready' : 'bad'}" data-plan="${esc(p.id)}"><i aria-hidden="true">${live ? '' : ic(p.status === 'done' ? 'check' : 'x', 14)}</i>
      <button class="shpo" data-act="shPlan"><b>${esc(p.topic)}</b><small>${esc(who)} · ${planSays(p)}${live ? ` · <span data-since="${esc(p.created_at)}">${planSpan(p.created_at)}</span>` : ''}</small></button>
      <button class="btn sm2${p.status === 'done' ? ' primary' : ''}" data-act="shPlan">${live ? '查看' : p.status === 'done' ? '看方案' : '去重试'}</button><button class="btn sm2" data-act="shDrop">${live ? '停止' : '不要了'}</button></li>`;
  }).join('')}</ul>`;
}
const navPlans = () => DUTY.plans.map(p => `<button class="nb nbplan${PLAN_LIVE.has(p.status) ? ' run' : ''}" data-act="shPlan" data-plan="${esc(p.id)}"><i aria-hidden="true"></i><span><b>${esc(p.topic)}</b><small class="muted">${planSays(p)}</small></span></button>`).join('');
function dutyShelfItem(b) {
  const gone = b.status === 'archived', inside = `${coverSvg(b, 128)}<span class="tlt"><span class="tlk"><b class="kind">${b.kind}</b><span class="sbadge">${gone ? '已删除' : DUTY_STATE[b.status] || '—'}</span></span>
    <span class="tlh">${esc(b.title)}</span>${b.desc ? `<span class="tlx">${esc(b.desc)}</span>` : ''}`;
  if (gone) return `<li class="tli gone" data-book="${esc(b.id)}"><span class="tld">${esc(b.date)}</span><div class="tlc">${inside}
    <span class="tlf"><button class="btn sm2" data-act="shBack">恢复</button><button class="btn sm2 danger" data-act="shErase">彻底删除</button></span></span></div></li>`;
  return `<li class="tli" data-book="${esc(b.id)}"><span class="tld">${esc(b.date)}</span><button class="tlc" data-act="bkOpen" data-id="${esc(b.id)}">${inside}
    <span class="tlf"><span class="small muted">当前分工</span><span class="agrow">${dutyChips(dutyTeam()) || '未分配'}</span></span></span></button>
    <button class="iconbtn sm tlmore" data-act="shMore" aria-haspopup="menu" aria-expanded="false" aria-label="${esc(b.title)}：更多操作" title="更多操作">⋯</button></li>`;
}

const shelfBook = id => DUTY.books.find(b => b.id === id) || DUTY.gone.find(b => b.id === id);
async function bookChange(b, change) {
  try { await API.req('PATCH', '/v1/learning/books/' + b.id, { version: b.version, ...change }) }
  catch (x) { await dutyAction(); throw Error(x.status === 409 ? '它刚刚有变化，请再试一次' : x.status === 404 ? '这本已经不在了' : '没有成功，请重试') }
  await dutyAction();
}
function bookRename(b) {
  vModal('改名', `<input class="field" name="title" maxlength="80" required aria-label="名称" value="${esc(b.title)}">`, '保存', async form => {
    const title = form.title.value.trim();
    if (!title) throw Error('名称不能是空的');
    if (title !== b.title) await bookChange(shelfBook(b.id) || b, { title });
  }, 'shelf-rename');
}
function bookAway(b) {
  vModal(`删除「${b.title}」？`, '<p style="margin:0">会移到「已删除」，之后可以恢复。正在进行的写作会停下，已发布的公开页会下线。</p>', '删除', async () => {
    await bookChange(shelfBook(b.id) || b, { archived: true });
    toast('已移到「已删除」');
  }, 'shelf-away');
}
function bookErase(b) {
  vModal(`彻底删除「${b.title}」？`, '<p style="margin:0">正文、批注、图钉和这本书的考核记录都会删掉，不能恢复。知识网里的知识点、导入的资料和笔记会保留。</p>', '彻底删除', async () => {
    try { await API.req('DELETE', '/v1/learning/books/' + b.id) }
    catch (x) { if (x.status !== 404) throw Error(x.status === 409 ? '它已经恢复，没有删除' : '没有删掉，请重试') }
    await dutyAction();
    toast('已彻底删除');
  }, 'shelf-erase');
}
// The same actions for the ⋯ button and a right click.
LIVE.bookMenu = id => {
  const b = shelfBook(id), item = (icon, name, run) => ({ icon, name, run });
  if (!b) return [];
  if (b.status === 'archived') return [item('refresh', '恢复', () => void bookChange(b, { archived: false }).then(() => toast('已恢复'), x => toast(x.message))), item('x', '彻底删除', () => bookErase(b))];
  return [item('book', '去读', () => void openLiveBook(b)), item('wand', '生成工坊', () => { S.bk.job = b.id; S.ws = 'learning'; openPanel('forge'); render(); void dutyAction() }),
    item('pen', '改名', () => bookRename(b)), item('x', '删除', () => bookAway(b))];
};
// A learning space: its web of points, and the books in it. Points and materials outlive it.
async function spaceChange(send) {
  try { await send() }
  catch (x) {
    if (x.status === 409 && x.details?.reason === 'books') throw Error('里面还有没删除的书，请先在学习收纳里删除它们');
    if (x.status !== 404) throw Error(x.status === 409 ? '它刚刚有变化，请刷新后再试' : '没有成功，请重试');
  }
  await Promise.all([liveLearning(), LIVE.plansChanged()]);
  render();
}
function spaceRename(s) {
  vModal('改名', `<input class="field" name="title" maxlength="80" required aria-label="名称" value="${esc(s.title)}">`, '保存', async form => {
    const title = form.title.value.trim();
    if (!title) throw Error('名称不能是空的');
    if (title !== s.title) await spaceChange(() => API.req('PATCH', '/v1/learning/spaces/' + s.id, { version: s.version, title }));
  }, 'space-rename');
}
function spaceErase(s) {
  const here = DUTY.books.filter(b => b.space_id === s.id), gone = DUTY.gone.filter(b => b.space_id === s.id).length;
  if (here.length) return vModal(`还不能删除「${s.title}」`, `<p style="margin:0">里面还有 ${here.length} 本书：${here.slice(0, 5).map(b => `《${esc(b.title)}》`).join('')}${here.length > 5 ? '等' : ''}。请先在学习收纳里删除它们。</p>`, '去学习收纳', async () => { openPanel('shelf'); render() }, 'space-erase');
  vModal(`删除学习空间「${s.title}」？`, `<p style="margin:0">这个空间的笔记、图解${gone ? `，以及「已删除」里的 ${gone} 本书` : ''}会一起删掉，不能恢复。知识点、联系和导入的资料会保留。</p>`, '删除', async () => {
    for (const p of DUTY.plans.filter(p => p.space_id === s.id)) await API.req('DELETE', '/v1/learning/plans/' + p.id).catch(() => null);
    await spaceChange(() => API.req('DELETE', '/v1/learning/spaces/' + s.id));
    toast('已删除');
  }, 'space-erase');
}
LIVE.spaceMenu = id => {
  const s = LEARN.spaces.find(x => x.id === id);
  return s ? [{ icon: 'pen', name: '改名', run: () => spaceRename(s) }, { icon: 'x', name: '删除学习空间', run: () => spaceErase(s) }] : [];
};
LIVE.planMenu = id => {
  const p = DUTY.plans.find(x => x.id === id);
  return p ? [{ icon: 'right', name: '打开', run: () => planShow(id) }, { icon: 'x', name: PLAN_LIVE.has(p.status) ? '停止' : '不要了', run: () => void planDrop(id) }] : [];
};
const planShow = id => void planWindow().then(w => w.show(id)).catch(() => toast('没有打开，请重试'));
async function planDrop(id) {
  const live = PLAN_LIVE.has(DUTY.plans.find(p => p.id === id)?.status);
  try { await API.req('DELETE', '/v1/learning/plans/' + id) } catch (x) { if (x.status !== 404) return toast('没有成功，请重试') }
  toast(live ? '已停止' : '已放到一边');
  await LIVE.plansChanged();
}
// Only what changed is drawn: the plan window calls this after it starts, stops or settles one.
LIVE.plansChanged = async () => {
  const owner = LIVE.uid, before = planSign(DUTY.plans), found = await readPlans();
  if (owner !== LIVE.uid) return;
  DUTY.plans = found;
  if (planSign(found) !== before) render();
};
let plansAt = 0;
setInterval(() => {
  if (!LIVE.on || document.visibilityState !== 'visible' || !DUTY.plans.some(p => PLAN_LIVE.has(p.status))) return;
  for (const t of document.querySelectorAll('.shplans [data-since]')) { const now = planSpan(t.dataset.since); if (t.textContent !== now) t.textContent = now }
  if (Date.now() - plansAt < 6000 || !document.querySelector('.shplans,.nbplan') || document.activeElement?.matches('input,textarea,select')) return;
  plansAt = Date.now(); void LIVE.plansChanged();
}, 1000);
document.addEventListener('click', e => {
  const at = LIVE.on && e.target.closest('[data-act="spMore"],[data-act="shMore"],[data-act="shBack"],[data-act="shErase"],[data-act="shPlan"],[data-act="shDrop"]');
  if (!at) return;
  e.stopImmediatePropagation();
  const { act } = at.dataset, plan = at.closest('[data-plan]')?.dataset.plan, b = shelfBook(at.closest('[data-book]')?.dataset.book);
  if (act === 'spMore') return void LIVE.drop(at, LIVE.spaceMenu(at.dataset.space), at.getBoundingClientRect());
  if (act === 'shPlan') return planShow(plan);
  if (act === 'shDrop') { at.disabled = true; return void planDrop(plan) }
  if (!b) return;
  if (act === 'shMore') return void LIVE.drop(at, LIVE.bookMenu(b.id), at.getBoundingClientRect());
  if (act === 'shErase') return bookErase(b);
  at.disabled = true;
  bookChange(b, { archived: false }).then(() => toast('已恢复'), x => toast(x.message));
}, true);
