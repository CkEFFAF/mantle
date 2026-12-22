// Handle real avatars before the prototype's colour/initial lookup. An avatar can
// be inside a conversation button, so only the avatar opens the editor there.
let botOpenRevision = 0;
window.addEventListener('click', async event => {
  if (!LIVE.on || event.target.closest('#botpop')) return;
  const rev = ++botOpenRevision;
  const anchor = event.target.closest('[data-studio-bot]');
  if (!anchor) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  const key = anchor.dataset.studioBot, id = LIVE.idOf[key], owner = LIVE.uid;
  const available = () => LIVE.on && owner && owner === LIVE.uid && id &&
    /^b[0-9a-f]{32}$/.test(key) && key === 'b' + id.replaceAll('-','') &&
    LIVE.idOf[key] === id && LIVE.keyOf[id] === key && LIVE.bots.some(b => b.id === id);
  if (!available()) return toast('无法读取这个 Bot，请刷新工作面。');
  try {
    const { openBotEditor } = await import('/studio/bot-editor.js?v=__BOT_EDITOR_TAG__');
    if (rev !== botOpenRevision || !available() || !anchor.isConnected) return;
    openBotEditor({
      anchor, key, id, owner, available, LIVE, API, esc, ic, av, toast, stepUp, reloadWorkspaces,
      canChat: () => WS[S.ws]?.convs.some(c => c.id === key),
      automation(data) {
        automationCheck(data,'all',LIVE.spaces);
        if (!data.bots.some(b=>b.bot_id===id)) throw Error();
        return {badge:automationContent('all','card',id,{data}),
          items:data.items.filter(row=>row.enabled && row.bot_id===id)};
      },
      openMemory(bot) {
        if (!available() || bot.id!==id) return;
        openPrivateMemory(owner,bot);
      },
      chat() {
        S.mg.s = null;
        renderMgmt();
        S.conv[S.ws] = key;
        S.atab = 'chat';
        S.asst = true;
        render();
        void loadMessages(S.ws, key);
      },
    });
  } catch {
    if (rev === botOpenRevision && available()) toast('Bot 详情加载失败，请重新打开。');
  }
}, true);
