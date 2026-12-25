// Included inside startPlayer. Pin numbers are scoped to this frame and
// this chapter. Neither note text nor annotation identifiers enter the frame.
let savedPins = [], pinStep = -1;
if (bridge.canAsk) {
  const ask = document.createElement('button');
  ask.className='tool'; ask.id='askhere'; ask.textContent='就地问';
  ask.onclick=()=>{
    if (!last) return;
    stop();
    bridge.postMessage({askHere:last.step});
  };
  document.getElementById('askfig').after(ask);
}
if (bridge.canZoom) {
  const zoom = document.createElement('button');
  zoom.className='tool'; zoom.id='zoom'; zoom.textContent='放大';
  zoom.onclick=()=>bridge.postMessage({zoom:true});
  document.querySelector('.figtools').append(zoom);
}
// On a narrow screen the picture is wider than its card: keep what the step is about in view.
function follow() {
  const box = document.querySelector('.bfsvg'), st = SPEC.steps[last.step];
  if (box.scrollWidth <= box.clientWidth) return;
  // Where things will be once the step is done. What moves comes first, seen with where it started
  // if both fit.
  const boxes = render(SPEC,{step:last.step,params,skin}).boxes;
  const span = ids => { const at = ids.map(id=>boxes[id]); return [Math.min(...at.map(b=>b[0])),Math.max(...at.map(b=>b[0]+b[2]))]; };
  const list = x => [x||[]].flat().filter(id=>boxes[id]);
  const sent = (st.send||[]).slice(-1), wide = 640*box.clientWidth/$('wrap').offsetWidth;
  const both = list(sent.flatMap(m=>[m.from,m.to]));
  if (both.length===2) { const [a,b] = span(both); if (b-a>wide) both.shift(); }
  const ids = [both,list((st.move||[]).map(m=>m.id)),list((st.morph||[]).map(m=>m.to)),...[st.hi,st.x,st.o,st.show].map(list)].find(x=>x.length);
  if (!ids) return;
  const [from,to] = span(ids);
  box.scrollTo({left:(from+to)/2/640*$('wrap').offsetWidth+10-box.clientWidth/2,behavior:reduced?'auto':'smooth'});
}
function syncPins() {
  if (!last || last.step === pinStep) return;
  pinStep = last.step;
  follow();
  const pins = $('pins');
  pins.replaceChildren();
  for (const p of savedPins) {
    if (p.step !== pinStep) continue;
    const button = document.createElement('button');
    button.className = 'pin';
    button.style.left = p.x+'%';
    button.style.top = p.y+'%';
    button.setAttribute('aria-label','批注 '+p.num);
    button.appendChild(document.createElement('span')).textContent = p.num;
    button.onpointerdown = event=>event.stopPropagation();
    button.onclick = ()=>bridge.postMessage({pin:p.num});
    pins.appendChild(button);
  }
}
bridge.onmessage = ({data})=>{
  if (typeof data?.full === 'boolean') {
    document.body.classList.toggle('full',data.full);
    const zoom = $('zoom'); if (zoom) zoom.textContent = data.full ? '退出放大' : '放大';
    return;
  }
  if (Array.isArray(data?.pins)) {
    savedPins = data.pins;
    pinStep = -1;
    syncPins();
  }
  const step = data?.seek;
  if (Number.isInteger(step) && step>=0 && step<SPEC.steps.length) {
    selected = Array.isArray(data.elements) ? data.elements : [];
    $('dots').children[step].click();
  }
};
