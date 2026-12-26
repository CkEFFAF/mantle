// V-07. Only stable references appear in Studio HTML. Each sandbox gets the
// selected visual, never the chapter, the book, credentials or the user's drafts.
function visualCard(v,{section,block,caption,skin,sheet=false,compact=false}={}) {
  if (section && !figureShown(v,section.blocks[block])) return '';
  const mode = compact?'thumb':sheet?'sheet':'player';
  const title = esc(caption || v.title);
  const where = section ? `data-section="${esc(section.id)}" data-block="${block}" data-revision="${section.revision}"` : '';
  return `<iframe data-live-visual="${esc(v.id)}" data-space="${esc(v.space_id)}" data-version="${v.version}"
    data-mode="${mode}" data-skin="${skin==='chalk'?'chalk':skin==='studio'?'studio':''}" ${where}
    title="${title}" sandbox="allow-scripts" loading="lazy" referrerpolicy="no-referrer"
    style="border:0;display:block;width:100%;height:${compact?'100%':'360px'};${compact?'pointer-events:none':''}"
    ${compact?'tabindex="-1" aria-hidden="true"':''} src="/studio/visual-player.html?v=__VISUAL_TAG__"></iframe>`;
}
function currentFigure(frame) {
  if (!frame.isConnected || !LIVE.on || S.ws!=='learning') return;
  const d = frame.dataset;
  const v = getLearningVisuals(d.space).find(x=>x.id===d.liveVisual && x.version===Number(d.version));
  if (!v || v.status==='rejected') return;
  if (!d.section) return S.lc===v.space_id ? {v} : null;
  if (!activeReader(reader) || reader.book.space_id!==v.space_id) return;
  const section = reader.sections?.find(s=>s.id===d.section && s.revision===Number(d.revision));
  const index = Number(d.block), b = section?.blocks[index];
  if (b?.t==='fig' && figureShown(v,b) && [v.id,v.key].includes(b.visual_id)) return {v,section,index,block:b};
}
const figurePorts = new WeakMap(), pendingFigureJump = new WeakMap();
function marksForFigure(frame) {
  if (!frame.dataset.section || S.readerView || !activeReader(reader)) return [];
  return (reader.marks?.items||[]).filter(x=>x.pos?.visual && x.num &&
    x.a.anchor.section_id===frame.dataset.section && x.pos.j===Number(frame.dataset.block));
}
function syncFigurePins(frame) {
  const port = figurePorts.get(frame);
  if (!port) return;
  const pins = [];
  for (const {a,num} of marksForFigure(frame)) {
    const {x,y,step} = a.anchor;
    if ([x,y].every(n=>Number.isFinite(n) && n>=0 && n<=100)) pins.push({x,y,step,num});
  }
  port.postMessage({pins});
}
function jumpToFigure(mark) {
  const frame = [...document.querySelectorAll('[data-live-book] iframe[data-section]')]
    .find(f=>marksForFigure(f).includes(mark));
  if (!frame || !currentFigure(frame)) return toast('当前图解不可用');
  const {step,elements} = mark.a.anchor;
  frame.scrollIntoView({block:'center'});
  const port = figurePorts.get(frame);
  const message = {seek:step,elements};
  if (port) port.postMessage(message);
  else pendingFigureJump.set(frame,message);
}
function draftVisualQuestion(v,question,context) {
  const assigned = DUTY.assigned?.['learning.extract'], cid = LIVE.keyOf[assigned];
  if (!assigned || DUTY.failed || dutyBot(assigned)?.status!=='active' || !cid || cid==='g' ||
      LIVE.idOf[cid]!==assigned || !WS.learning.convs.some(c=>c.id===cid)) {
    return toast('请先在生成工坊分配学习教练，问题尚未发送');
  }
  const step = context.anchor.step, selected = context.anchor.elements.join('、');
  const body = ['《'+v.title+'》第 '+(step+1)+' 步',selected,
    v.spec.steps[step].say||v.spec.steps[step].caption, question].filter(Boolean).join('\n');
  syncDraftRoom();
  S.conv.learning=cid; S.asst=true; S.atab='chat'; S.fs=null;
  render();
  const input = document.getElementById('ask');
  input.value += (input.value?'\n':'') + body;
  input.focus();
  void loadMessages('learning',cid).catch(()=>toast('无法加载学习教练的消息'));
}
async function handleFigure(frame,owner,{type,payload}) {
  if (!currentFigure(frame) || !payload || typeof payload!=='object') return;
  // Exercises and freehand strokes are local. Never treat messages as
  // permissions to send, publish, grade, write notes or approve candidates.
  if (!['mantle.visual.ask','mantle.visual.note','mantle.visual.copy'].includes(type)) return;
  await learningOwner(owner);
  const item = currentFigure(frame);
  if (!item) return;
  const {v,section,index,block} = item;
  if (type==='mantle.visual.copy') {
    if (typeof payload.ref!=='string' || !payload.ref.startsWith('[[visual:') || payload.ref.length>2000) return;
    if (!navigator.clipboard) return toast('无法复制引用');
    try { await navigator.clipboard.writeText(payload.ref); toast('引用已复制') }
    catch { toast('无法复制引用') }
    return;
  }
  const anchor = type==='mantle.visual.ask' ? payload.context?.anchor : payload.anchor;
  if (!anchor || anchor.kind!=='visual' || !Number.isInteger(anchor.step) || anchor.step<0 ||
      anchor.step>=v.spec.steps.length || !Array.isArray(anchor.elements) || anchor.elements.length>64 ||
      !anchor.elements.every(id=>typeof id==='string' && id.length<=120)) return;
  if (type==='mantle.visual.ask') {
    if (typeof payload.question==='string' && payload.question.trim() && payload.question.length<=2000)
      draftVisualQuestion(v,payload.question.trim(),payload.context);
    return;
  }
  if (typeof payload.text!=='string' || !payload.text.trim() || payload.text.length>2000) return toast('请填写 1 到 2000 字的批注');
  if (!section) return openLiveNote(v.space_id,'《'+v.title+'》第 '+(anchor.step+1)+' 步\n'+payload.text,'reading');
  if (S.readerView || !reader.marks || reader.marks.loading || reader.marks.busy || reader.saving)
    return toast('请在章节加载完成后退出读者视图，再添加批注');
  const point = Array.isArray(payload.pos) ? payload.pos : [payload.pos?.x,payload.pos?.y];
  const pos = Array.isArray(point) && point.length===2 && point.every(n=>Number.isFinite(n)&&n>=0&&n<=100)
    ? {x:point[0],y:point[1]} : {};
  readerVisualNote(reader,section,{chapter_id:reader.chapter.id,section_id:section.id,block_idx:index,
    kind:'visual',visual_id:block.visual_id,step:anchor.step,elements:anchor.elements,...pos},payload.text);
}
window.addEventListener('message',event=>{
  if (event.origin!=='null' || event.data?.type!=='mantle.visual.ready' || event.ports.length!==1) return;
  const frame = [...document.querySelectorAll('iframe[data-live-visual]')].find(f=>f.contentWindow===event.source);
  if (!frame || frame.dataset.connected) return;
  const item = currentFigure(frame);
  if (!item) return;
  frame.dataset.connected='1';
  const {v} = item, owner=LIVE.uid, port=event.ports[0], mode=frame.dataset.mode;
  const spec = {...v.spec,title:v.title,id:v.id,skin:frame.dataset.skin||v.spec.skin||'studio'};
  if (!spec.renderer && spec.components.every(c=>!c.id)) spec.components=spec.components.map((c,i)=>({...c,id:'part'+i}));
  port.onmessage=({data})=>{
    if (!frame.isConnected || owner!==LIVE.uid) { port.close(); return }
    if (mode==='thumb') return;
    if (data?.zoom===true) return void (document.fullscreenElement===frame?document.exitFullscreen():frame.requestFullscreen()).catch(()=>toast('这个浏览器不能放大'));
    // What it opens would be hidden behind the enlarged picture.
    if (document.fullscreenElement===frame && (data?.type||data?.pin!==undefined||data?.askHere!==undefined)) void document.exitFullscreen().catch(()=>{});
    if (item.section && Number.isInteger(data?.askHere) && currentFigure(frame) && !S.readerView &&
        data.askHere>=0 && data.askHere<v.spec.steps.length) {
      const k=reader.sections.indexOf(item.section);
      if (k>=0) openReaderQuestion(reader,k,item.index,frame,{chapter_id:reader.chapter.id,
        section_id:item.section.id,block_idx:item.index,kind:'visual',visual_id:item.block.visual_id,
        figure_id:v.id,step:data.askHere,elements:[]});
      return;
    }
    if (Number.isSafeInteger(data?.pin)) {
      const x = marksForFigure(frame).find(m=>m.num===data.pin);
      if (x) scrollMark(`[data-mcard="${x.i}"]`);
      return;
    }
    if (Number.isFinite(data?.height)) frame.style.height=Math.max(80,Math.min(1800,data.height+2))+'px';
    else if (data?.type) void handleFigure(frame,owner,data).catch(()=>toast('图解操作未完成，请重新打开'));
  };
  port.postMessage({spec,explanation:v.explanation,mode,canAsk:!!item.section,canZoom:mode==='player'&&!!document.fullscreenEnabled});
  if (mode==='player') frame.addEventListener('fullscreenchange',()=>port.postMessage({full:document.fullscreenElement===frame}));
  if (item.section) {
    figurePorts.set(frame,port);
    syncFigurePins(frame);
    if (pendingFigureJump.has(frame)) {
      port.postMessage(pendingFigureJump.get(frame));
      pendingFigureJump.delete(frame);
    }
  }
});
