// Blocks beyond plain text, and the diagrams a section asks for in the place it asked for them.
{
  const style = document.createElement('style');
  style.textContent = `/* What only the learning pages need, so the first screen does not carry it. */
.bstep{display:flex;gap:10px;align-items:baseline;margin:22px 0 6px;font-size:1.08em;font-weight:700;line-height:1.5}
.bstep i{flex:none;display:grid;place-items:center;width:24px;height:24px;border-radius:50%;background:var(--accent-soft);color:var(--accent);font:700 13px/1 system-ui,sans-serif;font-variant-numeric:tabular-nums;transform:translateY(-1px)}
.btable,.bcode{margin:16px 0;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--surface)}
.btable figcaption,.bcode figcaption{display:flex;align-items:center;gap:8px;padding:8px 14px;border-bottom:1px solid var(--line2,var(--line));font-size:.9em;font-weight:600}.bcode figcaption small{margin-left:auto;color:var(--muted);font-weight:400}
.btable>div{overflow-x:auto}.btable table{border-collapse:collapse;width:100%;font-size:.92em;font-variant-numeric:tabular-nums}
.btable th,.btable td{padding:8px 14px;text-align:left;vertical-align:top;line-height:1.6;min-width:64px}.btable th{background:var(--gray-soft);font-weight:600;white-space:nowrap}.btable tbody tr+tr td{border-top:1px solid var(--line2,var(--line))}
.bcode pre{margin:0;padding:12px 14px;border-radius:0;overflow-x:auto;font:13px/1.7 ui-monospace,SFMono-Regular,Menlo,monospace;tab-size:2}.bcode pre code{padding:0;background:none;color:inherit;font:inherit}
.bfigd{margin:18px 0}iframe[data-live-visual]:fullscreen{background:var(--bg)}.bfigb{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:8px 2px 0;font-size:13px;color:var(--muted)}.bfigb span{flex:1;min-width:160px}
.bfigwait{display:flex;gap:12px;align-items:center;margin:18px 0;padding:16px;border:1px dashed var(--line);border-radius:12px;color:var(--muted);font-size:14px;line-height:1.6}.bfigwait b{display:block;color:var(--fg)}
.km2h>div:first-child{display:flex;align-items:center;gap:4px}.km2h>div:first-child .iconbtn{order:1;font-size:18px;color:var(--muted)}
/* 公开站预览里的图解 */
.sitefig{margin:14px 0}.sitefig figcaption{font-weight:600}.sitefig ol{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(min(260px,100%),1fr))}.sitefig img{display:block;width:100%;border:1px solid var(--line);border-radius:10px;background:#fff}.sitefig span{display:block;margin-top:4px;font-size:12.5px;line-height:1.5}
/* 收纳：进行中的方案、每本书的操作、已删除 */
.tlmore{position:absolute;right:6px;top:10px;font-size:18px;line-height:1;color:var(--muted)}.tli>.tlc{padding-right:46px}.tli.gone .cover{filter:grayscale(1);opacity:.6}.tli.gone .tlh{color:var(--muted)}.btn.danger{color:var(--rose)}
.shplans{list-style:none;margin:10px 0 14px;padding:0;display:grid;gap:8px}.shplans li{display:flex;align-items:center;gap:8px;padding:10px 12px;border:1px solid var(--line);border-radius:12px;background:var(--surface)}.shplans li.ready{border-color:var(--accent)}
.shplans li>i{flex:none;display:grid;place-items:center;box-sizing:border-box;width:18px;height:18px;color:var(--accent)}.shplans li.bad>i{color:var(--rose)}.shplans li.run>i,.nbplan.run>i{border:2px solid color-mix(in srgb,var(--accent) 25%,transparent);border-top-color:var(--accent);border-radius:50%;animation:shspin .9s linear infinite}@keyframes shspin{to{transform:rotate(1turn)}}
.shpo{flex:1;min-width:0;display:grid;gap:1px;text-align:left}.shpo b,.shpo small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.shpo b{font-size:14px;font-weight:600}.shpo small{font-size:12.5px;color:var(--muted)}.shplans .btn{flex:none}
.nbplan>i{flex:none;box-sizing:border-box;width:16px;height:16px;margin:0 5px;border-radius:50%;border:5px solid var(--accent-soft);background:var(--accent)}.nbplan.run>i{background:none}
@container (max-width:560px){.shplans li{flex-wrap:wrap}.shpo{flex-basis:calc(100% - 26px)}.shplans .btn{margin-left:26px}.shplans .btn+.btn{margin-left:0}.tlmore{top:0;right:0}}
@media (prefers-reduced-motion:reduce){.shplans li.run>i,.nbplan.run>i{animation-duration:4s}}`;
  document.head.append(style);
}
const stepNumber = (r,k,j) => r.sections[k].blocks.slice(0,j+1).filter(b=>b.t==='step').length;
const stepHtml = (b,r,k,j) => `<h3 class="bstep"><i aria-hidden="true">${stepNumber(r,k,j)}</i><span>${readerText(b.text)}</span></h3>`;
const tableHtml = b => `<figure class="btable">${b.title?`<figcaption>${readerText(b.title)}</figcaption>`:''}<div><table><thead><tr>${b.head.map(c=>`<th scope="col">${readerText(c)}</th>`).join('')}</tr></thead>
  <tbody>${b.rows.map(row=>`<tr>${row.map(c=>`<td>${readerText(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div></figure>`;
const codeHtml = b => `<figure class="bcode">${b.title||b.lang?`<figcaption>${esc(b.title||'')}<small>${esc(b.lang||'')}</small></figcaption>`:''}<pre tabindex="0"><code>${esc(b.text)}</code></pre></figure>`;

const figureOf = (r,b) => { const rows=getLearningVisuals(r.book.space_id); return rows.find(v=>v.id===b.visual_id) || rows.find(v=>v.key===b.visual_id) };
// One the text asked for is shown before it is approved, marked as a draft. Any other needs approval first.
const figureShown = (v,b) => v.status==='approved' || v.status==='candidate' && !!b?.idea;
function figureHtml(b,r,k,j) {
  const v = figureOf(r,b), name = esc(b.caption || '图解');
  if (v && figureShown(v,b)) {
    const card = visualCard(v,{section:r.sections[k],block:j,caption:b.caption});
    return v.status==='approved' ? card : `<div class="bfigd" data-figure-draft="${esc(v.id)}">${card}
      <div class="bfigb"><span>${name} · ${esc(v.executor||'Bot')} 画的草稿</span><button class="btn sm2" data-figact="back">退回重画</button><button class="btn primary sm2" data-figact="keep">采用</button></div></div>`;
  }
  if (!b.idea) return `<figure class="bfig" data-pending-figure="${k}-${j}"><figcaption>${name} · 暂无可用图解</figcaption></figure>`;
  const says = v ? '已退回，新的一版画好后会出现在这里' : DUTY.assigned?.['learning.visual'] ? '还没画好，画好后会出现在这里' : '还没有 Bot 负责画图，去生成工坊分配';
  return `<div class="bfigwait" data-pending-figure="${k}-${j}">${ic('image',20)}<span><b>${name}</b>${says}</span></div>`;
}
function repaintFigure(r,v) {
  for (const [k,s] of (r.sections||[]).entries()) for (const [j,b] of s.blocks.entries()) {
    if (b.t!=='fig' || ![v.id,v.key].includes(b.visual_id)) continue;
    const slot = document.querySelector(`[data-live-book] [data-eblock="${k}:${j}"]`);
    const old = slot?.querySelector('[data-figure-draft],[data-pending-figure]');
    if (old) old.outerHTML = figureHtml(b,r,k,j); else renderMain();
  }
}
async function figureDecision(button) {
  const r = reader, id = button.closest('[data-figure-draft]')?.dataset.figureDraft;
  const rows = activeReader(r) ? getLearningVisuals(r.book.space_id) : [], v = rows.find(x=>x.id===id);
  if (!v) return;
  const settle = async send => {
    await learningOwner(r.owner);
    try { await send() }
    catch (x) {
      if (x.status===409) await loadLearningVisuals(r.book.space_id,true).catch(()=>{});
      throw Error(x.status===409?'这张图刚刚有变化，请核对最新的一版':x.status===422?'这张图没有通过校验，请退回重画':'没有成功，请重试');
    }
    await loadLearningVisuals(r.book.space_id,true).catch(()=>{});
    if (activeReader(r)) repaintFigure(r,v);
  };
  if (button.dataset.figact==='keep') {
    button.disabled = true;
    try { await settle(()=>API.post('/v1/learning/visuals/'+v.id+'/decide',{action:'approve',version:v.version})); toast('已采用，也收进了图形库') }
    catch (x) { button.disabled = false; toast(x.message) }
    return;
  }
  vModal('退回重画', '<label class="small muted" for="fig-note">哪里不好，想怎么改</label><textarea class="field" id="fig-note" name="note" rows="4" maxlength="500" required placeholder="例如：第 3 步看不出来是谁指向谁，把表里的行画出来"></textarea>', '退回', async form => {
    const note = form.note.value.trim();
    if (!note) throw Error('写一句要改什么，Bot 才知道怎么改');
    await settle(()=>API.post('/v1/learning/visuals/'+v.id+'/return',{note,version:v.version}));
    toast('已退回，Bot 会照你说的重画');
  }, 'fig-back');
}
document.addEventListener('click',e=>{
  const button = LIVE.on && e.target.closest('[data-figact]');
  if (button) void figureDecision(button);
});
// While a figure is still being drawn, look now and then. The gallery keeps its own place, so not over it.
setInterval(()=>{
  const r = reader;
  if (document.hidden || !activeReader(r) || !document.querySelector('[data-live-book] .bfigwait') || document.querySelector('[data-live-visuals]')) return;
  void loadLearningVisuals(r.book.space_id,true).catch(()=>{});
},20000);
