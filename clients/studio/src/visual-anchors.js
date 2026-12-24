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
  const ids = [st.hi,st.x,st.o,st.show].map(x=>[x||[]].flat().filter(id=>last.boxes[id])).find(x=>x.length);
  if (!ids) return;
  const at = ids.map(id=>last.boxes[id]), from = Math.min(...at.map(b=>b[0])), to = Math.max(...at.map(b=>b[0]+b[2]));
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
