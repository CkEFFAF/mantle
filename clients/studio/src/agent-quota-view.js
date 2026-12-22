/* Plan usage of the coding agents: next to a bot's name, in the resource panel and as a pin in the top bar. */
export function mountQuotas({ LIVE, S, API, esc, pinb, paint }) {
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: '/studio/agent-quota.css?v=__QUOTA_CSS__' }));
  const agentName = id => ({ claude: 'Claude Code', codex: 'Codex', gemini: 'Gemini CLI', opencode: 'OpenCode' })[id.split('-')[0]] || id;
  const items = () => API.quotas?.items || [], title = q => agentName(q.agent) + ' · ' + q.device;
  const near = q => q.windows.some(w => !quotaGone(w) && w.used_percent >= 80);
  const card = q => `<section class="rsc" data-resource-card="agent"><h5>${esc(title(q))}${near(q) ? ' <span class="pill warn">接近上限</span>' : ''}${pinb('ag')}</h5>${quotaRows(q, esc)}</section>`;
  // The bot of a conversation, when an agent on a device answers for it.
  const run = cid => { const r = LIVE.bots?.find(b => b.id === LIVE.idOf?.[cid])?.runtime; return r?.kind === 'acp' ? r : null };
  const badge = cid => { const r = run(cid); return r ? quotaRings(quotaFind(API, r.device_id, r.agent), esc) : '' };
  const show = () => { for (const at of document.querySelectorAll('[data-quota-of]')) at.innerHTML = badge(at.dataset.quotaOf) };
  quotaTips(API, { esc, agentName });
  document.addEventListener('mantle:quotas', () => { show(); paint(true) });
  show();
  setInterval(() => { if (document.visibilityState === 'visible') read() }, 60000);
  function read(force) {
    const used = [...document.querySelectorAll('[data-quota-of]')].some(at => run(at.dataset.quotaOf));
    if (used || S.pins.ag || document.querySelector('#xmWin [data-resource-body]')) void quotaRead(API, force === true);
  }
  return {
    badge, read,
    entries: () => items().map(q => ['agent:' + q.device_id + '|' + q.agent, title(q), '订阅额度 · 5 小时与一周', () => card(q)]),
    // With several agents the one closest to its limit speaks.
    pin() {
      const top = q => Math.max(-1, ...quotaMain(q).filter(w => !quotaGone(w)).map(w => w.used_percent));
      const best = [...items()].sort((a, b) => top(b) - top(a))[0], main = best ? quotaMain(best) : [], value = w => quotaGone(w) ? 0 : Math.round(w.used_percent);
      return [best ? title(best) + ' · ' + (main.map(w => quotaLabel(w)[1] + ' 已用 ' + value(w) + '%').join('，') || '还没有额度数据') : '设备上的 Agent · 还没有额度数据',
        `<b class="small">${best ? esc(agentName(best.agent).split(' ')[0]) : 'Agent'}</b>` + (main.map(w => `<span class="q3${value(w) >= 80 ? ' warn' : ''}" style="--v:${value(w)}%"><small>${quotaLabel(w)[0]}</small>${value(w)}%</span>`).join('') || '<span class="small muted">—</span>')];
    },
  };
}
