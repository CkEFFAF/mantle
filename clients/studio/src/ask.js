/* 要你确认时的小窗：在点的地方旁边弹出，说清会发生什么，按钮写的是要做的事。第一次用到时才加载。 */
const CSS_TEXT = `
#uiask{box-sizing:border-box;width:min(380px,calc(100vw - 24px));margin:0;padding:18px 18px 14px;border:1px solid var(--line);border-radius:16px;background:var(--surface);color:var(--fg);box-shadow:0 22px 70px var(--shadow);font:inherit;overflow:auto;max-height:calc(100vh - 24px);animation:uiaskin .16s ease-out}
#uiask::backdrop{background:color-mix(in srgb,var(--fg) 12%,transparent)} #uiask[open]{display:block;position:fixed}
#uiask h3{display:flex;gap:10px;align-items:flex-start;margin:0;font-size:15.5px;line-height:1.5;font-weight:650;overflow-wrap:anywhere} #uiask h3 svg{flex:none;margin-top:3px;color:var(--accent)} #uiask.bad h3 svg{color:var(--rose)}
#uiask p{margin:7px 0 0 28px;color:var(--muted);font-size:13.5px;line-height:1.65;white-space:pre-line;overflow-wrap:anywhere} #uiask footer{display:flex;justify-content:flex-end;gap:8px;margin-top:16px}
#uiask footer .btn{min-width:72px;justify-content:center} #uiask.bad [value=yes]{background:var(--rose);border-color:var(--rose);color:var(--surface)}
@keyframes uiaskin{from{opacity:0;transform:translateY(6px) scale(.98)}} @media (prefers-reduced-motion:reduce){#uiask{animation:none}}
@media (max-width:760px){#uiask{inset:auto 12px 12px!important;width:auto;max-width:none}#uiask footer .btn{flex:1;min-height:44px}}`;

export function ask(text, ok, bad, at, ic, esc) {
  if (!document.getElementById('uiask-css')) document.head.append(Object.assign(document.createElement('style'), { id: 'uiask-css', textContent: CSS_TEXT }));
  document.getElementById('uiask')?.close();
  // 第一句是问题，后面是会发生什么。
  const [, title, more] = /^([\s\S]*?[？?])\s*([\s\S]*)$/.exec(text) || [, text, ''];
  const box = document.createElement('dialog'), from = document.activeElement;
  box.id = 'uiask'; box.className = bad ? 'bad' : ''; box.setAttribute('role', 'alertdialog'); box.setAttribute('aria-labelledby', 'uiask-t');
  box.innerHTML = `<form method="dialog"><h3 id="uiask-t">${ic(bad ? 'x' : 'help', 18)}<span>${esc(title)}</span></h3>${more ? `<p>${esc(more)}</p>` : ''}<footer><button class="btn sm2" value="no">取消</button><button class="btn primary sm2" value="yes" autofocus>${esc(ok)}</button></footer></form>`;
  document.body.append(box);
  return new Promise(done => {
    box.addEventListener('close', () => { box.remove(); from?.isConnected && from.focus?.({ preventScroll: true }); done(box.returnValue === 'yes') });
    box.addEventListener('click', e => { if (e.target === box) box.close('no') });
    // 窗口和菜单也听 Esc，只关这一层。
    box.addEventListener('keydown', e => e.stopPropagation());
    box.showModal();
    const w = box.offsetWidth, h = box.offsetHeight, [x, y] = at || [innerWidth / 2, innerHeight / 3];
    const under = y + 18 + h < innerHeight - 12;
    box.style.left = Math.max(12, Math.min(x - w / 2, innerWidth - w - 12)) + 'px';
    box.style.top = Math.max(12, under ? y + 18 : y - h - 18) + 'px';
  });
}
