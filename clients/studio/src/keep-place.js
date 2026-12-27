/* 重画不动读者的位置：每个面板连同里面的小滚动区、全屏层都记下来，画完放回去。
 * 后台引起的重画，内容可能稍后才填回来，那就等它够高再放；读者一动手就不再等。 */
export function mountPlaces(m) {
  let acted=-1e4;
  const scrolled=new Set();
  for(const t of ['click','change','submit','input'])document.addEventListener(t,()=>{acted=performance.now()},true);
  document.addEventListener('keydown',e=>{if(!/^(Arrow(Up|Down)|Page|Home|End| $)/.test(e.key))acted=performance.now()},true);
  m.addEventListener('scroll',e=>scrolled.add(e.target),true);
  const panelBox=p=>m.querySelector(`.gbody[data-panel="${CSS.escape(p)}"]`);
  function take(){
    const out=[];
    for(const b of m.querySelectorAll('.gbody[data-panel]')){scrolled.add(b);b.settle?.();for(const x of b.places||[])out.push(x)}
    for(const el of scrolled){
      const b=m.contains(el)&&el.closest('.gbody[data-panel]');if(!b||!(el.scrollTop||el.scrollLeft))continue;
      const c=el===b?'':el.classList[0];if(c===undefined)continue;
      const p=b.dataset.panel,i=c?[...b.getElementsByClassName(c)].indexOf(el):0;
      if(!out.some(x=>x.p===p&&x.c===c&&x.i===i))out.push({p,c,i,y:el.scrollTop,x:el.scrollLeft});
    }
    scrolled.clear();return out;
  }
  function put(all){
    const wait=performance.now()-acted>1500;
    for(const p of new Set(all.map(x=>x.p))){
      const b=panelBox(p);if(!b)continue;
      const settle=()=>{b.places=b.places.filter(x=>{
        if(p==='paper'&&b.querySelector('.reader'))return false;   // 阅读器自己记每篇读到哪里
        const el=x.c?b.getElementsByClassName(x.c)[x.i]:b;if(!el)return true;
        if(x.el!==el){x.el=el;x.got=undefined}   // 面板自己又填了一遍，换了新的元素
        // 不是内容变矮造成的移动，就是有人把它移到了别处。
        const now=el.scrollTop;if(x.got>=x.y-1&&Math.abs(now-x.got)<=1)return true;
        if(x.got!==undefined&&Math.abs(now-x.got)>1&&!(now<x.got&&now>=el.scrollHeight-el.clientHeight-1))return false;
        el.scrollTop=x.y;el.scrollLeft=x.x;x.got=el.scrollTop;scrolled.add(el);return true})};
      b.places=all.filter(x=>x.p===p).map(({got,el,...x})=>x);b.settle=settle;settle();
      if(!b.places.length)continue;
      if(!wait){queueMicrotask(()=>{settle();b.places=[]});continue}   // 随后同步装上的内容，这一刻已经在了
      const look=new MutationObserver(settle),on=['wheel','touchmove','pointerdown','keydown'];
      const stop=()=>{b.places=[];look.disconnect();clearTimeout(end);for(const t of on)b.removeEventListener(t,stop)},end=setTimeout(stop,8000);
      for(const t of on)b.addEventListener(t,stop,{passive:true});
      look.observe(b,{childList:true,subtree:true});
    }
  }
  return { take, put };
}
