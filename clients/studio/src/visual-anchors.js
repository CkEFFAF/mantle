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
function syncPins() {
  if (!last || last.step === pinStep) return;
  pinStep = last.step;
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
