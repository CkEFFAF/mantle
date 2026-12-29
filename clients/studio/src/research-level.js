// 设置 › 科研 › 自动化程度（0026）。点开这一页才加载。每改一项就保存，Bot 自己改不了这里。
export function mountLevel({ API, esc, toast, stepUp }) {
  const host = () => document.querySelector('#mgmt [data-level-page]');
  const STOP = 'research.run.stop';
  let said = null, busy = false, failed = false, members = [], titles = new Map();
  const scopeName = id => titles.get(id) || id.split(':').pop();
  const clock = n => String(Math.floor(n / 60)).padStart(2, '0') + ':' + String(n % 60).padStart(2, '0');
  const here = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null } catch { return null } };
  const nameOf = id => members.find(b => b.id === id)?.name || 'Bot';
  const row = (label, help, ctl) => `<div class="srow"><div class="sl"><b>${label}</b><small class="muted">${help}</small></div><div class="sc">${ctl}</div></div>`;
  const group = (title, rows) => `<section class="sgroup"><h3>${title}</h3><div class="sgbox">${rows}</div></section>`;
  function stopRows(ids, high) {
    if (!ids.length) return row('没必要再跑时停掉训练', '项目里还没有能做这件事的 Bot。', '');
    return ids.map(id => {
      const bot = members.find(b => b.id === id), name = esc(nameOf(id));
      const scopes = said.projects.filter(p => p.analyst_id === id).map(p => esc(scopeName(p.scope_id))).join('、');
      const help = `负责分析的项目有 ${scopes}。这个开关只修改该 Bot 在所有项目中的停训权限。${high ? '开启后可直接停训。' : '开启后仍需你确认。'}`;
      return row(`让 ${name} 停掉训练`, help, `<label class="switch"><input type="checkbox" data-level-set="stop" data-level-bot="${esc(id)}" ${bot?.tools?.includes(STOP) ? 'checked' : ''} ${!bot || busy ? 'disabled' : ''} aria-label="让 ${name} 停掉训练"><span></span></label>`);
    }).join('');
  }
  function pick(key, chosen, auto, label) {
    const list = members.filter(b => b.status === 'active' && said.projects.some(p => b.projects.includes(p.scope_id)));
    if (chosen && !list.some(b => b.id === chosen)) list.push(members.find(b => b.id === chosen) || { id: chosen, name: '已不在项目里的 Bot' });
    return `<select class="field" data-level-set="${key}" aria-label="${label}" ${busy ? 'disabled' : ''}><option value="">自动${auto ? '（' + esc(nameOf(auto)) + '）' : ''}</option>${list.map(b => `<option value="${esc(b.id)}" ${b.id === chosen ? 'selected' : ''}>${esc(b.name)}</option>`).join('')}</select>`;
  }
  const last = p => !p.reviewed ? '还没有复核过' : `${esc(p.reviewed.slice(5))} ${({ sent: '已交给 ' + esc(nameOf(p.reviewer_id)), empty: '没有新内容', limited: '次数或预算用完，没有复核' })[p.review_outcome] || ''}`;
  function paint() {
    const root = host();
    if (!root) return;
    if (!said) { root.innerHTML = `<div class="mgh"><div><h2>自动化程度</h2><p class="small muted">${failed ? '没有读到设置，请稍后再打开这一页。' : '正在读取…'}</p></div></div>`; return }
    const {levelSet: at, levelBot} = document.activeElement?.dataset || {}, high = said.level === 'high';
    const analysts = [...new Set(said.projects.map(p => p.analyst_id).filter(Boolean))];
    const level = (key, title, text) => `<button type="button" class="lvl" role="radio" aria-checked="${said.level === key}" data-level-set="level" data-v="${key}" ${busy ? 'disabled' : ''}><b>${title}</b><span>${text}</span></button>`;
    root.innerHTML = `<style>
.lvls{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(260px,100%),1fr));gap:12px;margin:4px 0 18px}
.lvl{display:grid;gap:6px;align-content:start;text-align:left;padding:14px 16px;border:1px solid var(--line);border-radius:12px;background:var(--surface);color:var(--fg)}
.lvl b{font-size:14.5px}.lvl span{font-size:12.5px;line-height:1.6;color:var(--muted)}.lvl:hover{border-color:var(--accent)}
.lvl[aria-checked=true]{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}
[data-level-page] .srow{flex-wrap:wrap}[data-level-page] .sl{flex:1 1 240px}[data-level-page] .sc{max-width:100%}[data-level-page] .sc .field{max-width:100%}</style>
      <div class="mgh"><div><h2>自动化程度</h2><p class="small muted">自动化档位对所有科研项目生效，停训权限按 Bot 设置。排实验、登记发现、新想法和变体的去留，不管哪一档都由你和 Bot 聊定。</p></div></div>
      <div class="lvls" role="radiogroup" aria-label="自动化程度">${level('standard', '标准', '实验跑完叫醒起它的 Bot。Bot 写的结果、分析和文档改动，等你采纳后才生效。')}${level('high', '高度自动化', '没人盯的实验跑完也有 Bot 分析，结果和分析直接写进记录，已有文档的修订直接生效。每晚由另一个 Bot 复核纠正。写错的可以在审计里撤销。')}</div>
      ${group('训练中途', row('到第几轮叫 Bot 看一眼', '用逗号隔开，如 40, 55, 70；留空就不叫。单个实验可以自己定：训练代码里写 mantle.look_at(40, 55)，或排队时加 --look-at。验证指标长时间不提升、变差时也会叫。', `<input class="field" data-level-set="look_at" inputmode="numeric" autocomplete="off" style="width:170px" placeholder="不叫" aria-label="到第几轮叫 Bot 看一眼" value="${said.look_at.join(', ')}" ${busy ? 'disabled' : ''}>`)
        + stopRows(analysts, high))}
      ${group('实验跑完', row('谁来分析', '只用于没有 Bot 盯着的实验；Bot 自己起的由它自己分析。', pick('analyst_id', said.analyst_id, analysts.length === 1 && analysts[0], '谁来分析')))}
      ${group('每晚复核' + (high ? '' : ' · 高度自动化时才做'), row('时间', `复核刚过去的一天，按 ${esc(said.zone || here() || 'UTC')} 时间。`, `<input class="field" type="time" data-level-set="review_at" aria-label="每晚复核时间" value="${clock(said.review_at)}" ${busy ? 'disabled' : ''}>`)
        + row('谁来复核', '核对当天的实验，以及其他 Bot 自动写入的记录和文档，错的改对，缺的补全。', pick('reviewer_id', said.reviewer_id, said.projects.map(p => p.reviewer_id).find(Boolean), '谁来复核'))
        + said.projects.map(p => row(esc(scopeName(p.scope_id)), `分析：${p.analyst_id ? esc(nameOf(p.analyst_id)) : '<b class="dwarn">项目里没有可用的 Bot</b>'} · 复核：${p.reviewer_id ? esc(nameOf(p.reviewer_id)) : '<b class="dwarn">项目里没有 Claude Bot，选一个才会复核</b>'}`, `<span class="small muted">${last(p)}</span>`)).join(''))}
      ${group('周报' + (high ? '' : ' · 高度自动化时才按时写'), row('哪天写', '几个 Bot 分工：挑重点实验、画框架图、整理发现和论文进展，再由复核的 Bot 核对。写在科研的「周报」面板。', `<select class="field" data-level-set="weekly_day" aria-label="哪天写周报" ${busy ? 'disabled' : ''}><option value="">不自动写</option>${[...'一二三四五六日'].map((d, i) => `<option value="${i}" ${said.weekly_day === i ? 'selected' : ''}>每周${d}</option>`).join('')}</select>`)
        + (said.weekly_day == null ? '' : row('几点', `汇总前七天，按 ${esc(said.zone || here() || 'UTC')} 时间。`, `<input class="field" type="time" data-level-set="weekly_at" aria-label="周报时间" value="${clock(said.weekly_at)}" ${busy ? 'disabled' : ''}>`)))}`;
    if (at) root.querySelector(`[data-level-set="${at}"]${at === 'level' ? '[aria-checked=true]' : levelBot ? '[data-level-bot="' + CSS.escape(levelBot) + '"]' : ''}`)?.focus({ preventScroll: true });
  }
  async function load() {
    try { [said, members] = await Promise.all([API.get('/v1/research/automation'), API.get('/v1/bots')]); failed = false }
    catch { failed = true }
    paint();
    const parent = said?.projects[0]?.scope_id.split('/project:')[0];
    if (!parent) return;
    try {
      const page = await API.get('/v1/scopes?' + new URLSearchParams({ parent, limit: '100' }));
      titles = new Map(page.items.filter(s => s.title).map(s => [s.id, s.title]));
      if (!busy && !host()?.contains(document.activeElement)) paint();
    } catch { /* 没有名字时用编号。 */ }
  }
  async function guarded(send) {
    try { return await send() }
    catch (e) { if (e.code !== 'step_up_required') throw e; if (!await stepUp()) return null; return await send() }
  }
  async function save(change, done) {
    if (busy || !said) return;
    const { level, analyst_id, reviewer_id, review_at, look_at, weekly_day, weekly_at, version } = said;
    busy = true; paint();
    try {
      const body = { level, analyst_id, reviewer_id, review_at, look_at, weekly_day, weekly_at, zone: said.zone || here(), version, ...change };
      const saved = await guarded(() => API.req('PUT', '/v1/research/automation', body));
      if (saved) { said = saved; toast(done) }
    } catch (e) {
      toast(e.status === 409 ? '刚刚在别处改过，已重新读取' : '没有保存成功，请重试');
      busy = false;
      return load();
    }
    busy = false; paint();
  }
  // 能不能停训练是这个 Bot 的权限，和「Bot 管理 › 权限」里是同一项。
  async function allowStop(id, on) {
    const bot = members.find(b => b.id === id);
    if (busy || !bot || !said.projects.some(p => p.analyst_id === id)) return;
    busy = true; paint();
    try {
      const now = await API.get('/v1/bots/' + bot.id), tools = new Set(now.tools.filter(t => t.startsWith('research.') || t === 'bot.remind'));
      tools[on ? 'add' : 'delete'](STOP);
      const saved = await guarded(() => API.patch('/v1/bots/' + bot.id, { version: now.version, research_tools: [...tools].sort() }));
      if (saved) { members = members.map(b => b.id === saved.id ? saved : b); toast(on ? bot.name + ' 可以停训练了' : bot.name + ' 不再停训练') }
    } catch { toast('没有保存成功，请重试') }
    busy = false; paint();
  }
  document.addEventListener('click', e => {
    const b = e.target.closest?.('[data-level-page] button[data-level-set="level"]');
    if (b && b.dataset.v !== said?.level) void save({ level: b.dataset.v }, b.dataset.v === 'high' ? '已开启高度自动化' : '已改为标准');
  });
  document.addEventListener('change', e => {
    const el = e.target.closest?.('[data-level-page] [data-level-set]'), key = el?.dataset.levelSet;
    if (!el || !said) return;
    if (key === 'stop') return void allowStop(el.dataset.levelBot, el.checked);
    if (key === 'look_at') {
      const parts = el.value.split(/[,，、\s]+/).filter(Boolean), list = [...new Set(parts.map(Number))].sort((a, b) => a - b);
      if (list.length > 12 || list.some(n => !Number.isInteger(n) || n < 1 || n > 1e6)) { toast('写轮次的数字，用逗号隔开，最多 12 个'); return paint() }
      return void save({ look_at: list }, list.length ? `到第 ${list.join('、')} 轮会叫 Bot 看一眼` : '不再按轮次叫 Bot');
    }
    if (key === 'weekly_day') return void save({ weekly_day: el.value === '' ? null : +el.value }, el.value === '' ? '不再自动写周报' : '每' + el.selectedOptions[0].text.slice(1) + '写周报');
    if (key === 'weekly_at') {
      const m = /^(\d\d):(\d\d)/.exec(el.value);
      return m ? void save({ weekly_at: +m[1] * 60 + +m[2] }, `${m[1]}:${m[2]} 开始写周报`) : paint();
    }
    if (key === 'review_at') {
      const m = /^(\d\d):(\d\d)/.exec(el.value);
      return m ? void save({ review_at: +m[1] * 60 + +m[2] }, `每天 ${m[1]}:${m[2]} 复核`) : paint();
    }
    void save({ [key]: el.value || null }, '已保存');
  });
  return { open() { said = null; paint(); void load() } };
}
