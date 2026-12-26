// L-12. Bind each private preview and confirmation to the reader that opened it.
// Only the server's filtered snapshot can be reviewed. Never render reader drafts here.
let liveSite=null;
function currentSite(p) {
  return liveSite===p && activeReader(p.reader) && p.reader.book.id===p.book && p.owner===LIVE.uid &&
    S.ws==='learning' && p.box.isConnected && document.querySelector('[data-live-book]');
}
function closeLiveSite(p) {
  if (!p || liveSite!==p) return;
  liveSite=null;
  p.watch.disconnect();
  p.box.remove();
  if (p.saving && p.stepping) document.querySelector('#vstep [data-vclose]')?.click();
  if (p.origin?.isConnected) p.origin.focus({preventScroll:true});
}
function siteStatusOk(s) {
  return s?.live===false || (s?.live===true && typeof s.slug==='string' && /^[a-z0-9]{12,32}$/.test(s.slug) &&
    s.path==='/v1/public/learning/'+s.slug && Number.isInteger(s.chapters) && s.chapters>=0);
}
function siteText(value) {
  if (typeof value!=='string') throw Error();
  return esc(value).replace(/\r\n?|\n/g,'<br>');
}
// Fail closed when a future manifest contains fields we cannot show.
function siteFields(obj,...keys) {
  if (!obj || typeof obj!=='object' || Array.isArray(obj) ||
      Object.keys(obj).some(key=>!keys.includes(key))) throw Error();
}
function siteBlock(b) {
  switch(b.t) {
    case 'p':
      siteFields(b,'t','s');
      return '<p>'+b.s.map(s=>{
        siteFields(s,'text','note');
        return siteText(s.text)+('note' in s?`<small class="muted">（${siteText(s.note)}）</small>`:'');
      }).join('')+'</p>';
    case 'fig':{
      siteFields(b,'t','n','title','steps');
      // Inside an image nothing can run or reach the page.
      const step=(s,i)=>{
        siteFields(s,'svg','say');
        if (typeof s.svg!=='string' || !s.svg.startsWith('<svg ')) throw Error();
        return `<li><img alt="" src="data:image/svg+xml,${esc(encodeURIComponent(s.svg))}"><span>${b.steps.length>1?`<b>${i+1}</b> `:''}${siteText(s.say)}</span></li>`;
      };
      return `<figure class="sitefig"><figcaption>${siteText(b.title)}</figcaption><ol>${b.steps.map(step).join('')}</ol></figure>`;
    }
    case 'step':
      siteFields(b,'t','text');
      return `<h4>${siteText(b.text)}</h4>`;
    case 'table':{
      siteFields(b,'t','title','head','rows');
      const cells=(row,tag)=>'<tr>'+row.map(c=>`<${tag}>${siteText(c)}</${tag}>`).join('')+'</tr>';
      return `<figure class="btable">${b.title?`<figcaption>${siteText(b.title)}</figcaption>`:''}<div><table><thead>${cells(b.head,'th')}</thead><tbody>${b.rows.map(row=>cells(row,'td')).join('')}</tbody></table></div></figure>`;
    }
    case 'code':
      siteFields(b,'t','title','text');
      return `<figure class="bcode">${b.title?`<figcaption>${siteText(b.title)}</figcaption>`:''}<pre><code>${siteText(b.text)}</code></pre></figure>`;
    case 'list':
      siteFields(b,'t','items');
      return '<ol>'+b.items.map(item=>`<li>${siteText(item)}</li>`).join('')+'</ol>';
    case 'note':case 'sum':case 'ans30':
      siteFields(b,'t','text');
      return `<p>${siteText(b.text)}</p>`;
    case 'flow':
      siteFields(b,'t','title','steps');
      return `<b>${siteText(b.title)}</b><ol>${b.steps.map(row=>`<li>${row.map(siteText).join(' · ')}</li>`).join('')}</ol>`;
    case 'cmp':{
      siteFields(b,'t','title','start','a','b');
      const side=v=>{
        siteFields(v,'h','steps','end');
        return `<b>${siteText(v.h)}</b><ol>${v.steps.map(item=>`<li>${siteText(item)}</li>`).join('')}</ol><p>${siteText(v.end)}</p>`;
      };
      return `<b>${siteText(b.title)}</b><p>${siteText(b.start)}</p>${side(b.a)}${side(b.b)}`;
    }
    default:throw Error();
  }
}
const siteLinks={pre:'前置',cause:'因果',part:'组成',ana:'类比',con:'对立',ex:'举例'};
function siteExtras(m) {
  let html='';
  if (m.notes!==undefined) html+=`<section class="lcard"><b>公开笔记 ${m.notes.length} 条</b>${m.notes.map(n=>{
    siteFields(n,'title','body');
    return `<h4>${siteText(n.title)}</h4><p>${siteText(n.body)}</p>`;
  }).join('')}</section>`;
  if (m.map!==undefined) {
    siteFields(m.map,'nodes','links');
    const nodes=m.map.nodes;
    const links=nodes.map(()=>[]);
    for (const l of m.map.links) {
      siteFields(l,'src','dst','type');
      if (!siteLinks[l.type] || !nodes[l.dst]) throw Error();
      links[l.src].push(`<li>${siteLinks[l.type]} → ${siteText(nodes[l.dst].label)}</li>`);
    }
    html+=`<section class="lcard"><b>知识网 ${nodes.length} 个知识点 · ${m.map.links.length} 条联系</b><ul>${nodes.map((n,i)=>{
      siteFields(n,'label','sense');
      return `<li><b>${siteText(n.label)}</b>${n.sense?'：'+siteText(n.sense):''}${links[i].length?`<ul>${links[i].join('')}</ul>`:''}</li>`;
    }).join('')}</ul></section>`;
  }
  return html;
}
function sitePreviewHtml(preview) {
  const m=preview.manifest;
  siteFields(m,'title','desc','chapters','notes','map');
  if (typeof preview.preview_digest!=='string' || !/^[a-f0-9]{64}$/.test(preview.preview_digest) ||
      !Array.isArray(m.chapters) || !m.chapters.length) throw Error();
  return `<h2 style="margin:0">${siteText(m.title)}</h2><p class="small muted" style="margin:0">${siteText(m.desc)}</p>
    ${m.chapters.map((ch,i)=>{
      siteFields(ch,'title','sections');
      return `<section class="lcard"><b>第 ${i+1} 章 · ${siteText(ch.title)}</b>
        ${ch.sections.map(s=>{
          siteFields(s,'title','blocks');
          return `<h4>${siteText(s.title)}</h4>${s.blocks.map(siteBlock).join('')}`;
        }).join('')}</section>`;
    }).join('')}${siteExtras(m)}`;
}
function paintSite(p) {
  if (!currentSite(p)) return;
  const live=p.status?.live, off=p.saving?'disabled':'';
  const action=(key,label,primary=false,disabled=false)=>`<button class="btn sm2 ${primary?'primary':''}" data-site="${key}" ${disabled?'disabled':off}>${label}</button>`;
  const show=p.html && !p.published;
  const confirming=p.confirm==='publish';
  const heading=live?'已发布':p.status?'预览':'公开站';
  const top=p.box.querySelector('.pubin')?.scrollTop||0;
  p.box.innerHTML=`<div class="lmbox pubbox" style="width:min(980px,100%);overflow-wrap:anywhere">
    <div class="lmh"><h3>${heading==='公开站'?heading:'公开站 · '+heading}</h3>
    ${p.status?`<span class="pill2 ${live?'run':''}">${live?'对外可见':'仅自己可见'}</span>`:''}
    <button class="iconbtn sm" data-site="close" aria-label="关闭" ${off}>${ic('x',16)}</button></div>
    ${p.loading?uiState('loading','正在读取公开站预览…',{lines:5}):`<div class="pubgrid">
      <div class="pubsite" style="min-width:0"><div class="pubbar small muted">${p.published?'已发布内容':'发布预览 · 仅自己可见'}</div>
        <div class="pubin" tabindex="0" style="max-height:60vh;overflow:auto">${p.html||'<span class="small muted">暂无可用预览</span>'}</div>
      </div>
      <div class="pubset" style="min-width:0"><b>发布位置</b>
        <span class="small">Mantle 实例公开页</span>
        ${live?`<a target="_blank" rel="noopener noreferrer" class="link small" href="${p.status.path}">${esc(location.origin+p.status.path)}</a>
          <span class="small muted">当前对外公开 ${p.status.chapters} 章</span>`:''}
        ${p.error?`<p class="small badc" role="alert">${esc(p.error)}</p>`:''}
        ${p.notice?`<p class="small" role="status">${esc(p.notice)}</p>`:''}
        ${show?`<b>附加内容</b><label class="chk"><input type="checkbox" data-site-figures ${p.figures?'checked':''} ${p.confirm?'disabled':off}> 图解（只含已采用的）</label><label class="chk"><input type="checkbox" data-site-notes ${p.notes?'checked':''} ${p.confirm?'disabled':off}> 公开笔记</label>
          <label class="small">知识网 <select class="chip laysel" data-site-map ${p.confirm?'disabled':off}>${
            [['none','不公开'],['partial','只含已公开章节的知识点'],['all','这个学习空间的全部知识点']].map(([v,t])=>
              `<option value="${v}" ${p.map===v?'selected':''}>${t}</option>`).join('')}</select></label>
          <b>发布前检查</b><ul class="small pubchk">
          <li class="ok">定稿章节 ${p.count} 章，已排除标为无出处的句子</li>
          <li class="ok">${p.figures?`图解 ${p.drawn} 张，访客可以一步步看`:'图解不公开'}</li>
          <li class="ok">${p.notes?'只包含标为「公开」的笔记':'笔记不公开'}，${p.map==='none'?'知识网不公开':'知识网只含名称、一句话含义和已确认的联系'}</li>
          <li class="ok">批注、练习记录和掌握度不公开</li>
          <li>未自动核验版权、引文出处和改写比例。请检查全文，单处引用不超过两句并附原文链接。</li>
          </ul><label class="chk"><input type="checkbox" data-site-review ${p.checked?'checked':''} ${p.confirm?'disabled':off}>
          我已核对预览和隐私，确认有权公开这些内容</label>`:''}
        ${show?'<span class="small muted">导出的压缩包可放到自己的网站。Mantle 无法撤回它，需要你自己删除。</span>':''}
        ${p.confirm?`<p class="small badc">${confirming?
          `任何人都能访问这 ${p.count} 章。${live?'重新发布将替换当前公开页，原链接失效。':''}确定发布？`:
          '撤回后，原链接将无法访问。已保存的副本不会被删除。确定撤回？'}</p>
          <div class="ksr">${action('commit',confirming?'确定发布':'确定撤回',true)}${action('cancel','取消')}</div>`:
          `<div class="ksr">${show?action('publish',live?'重新发布':'发布',true,!p.checked)+action('export','导出静态站',false,!p.checked):''}
            ${live?action('withdraw','撤回发布'):''}${action('refresh','重新预览')}</div>`}
      </div></div>`}</div>`;
  const panel=p.box.querySelector('.pubin');
  if (panel) panel.scrollTop=top;
  p.box.querySelector(p.confirm?'[data-site=cancel]':'[data-site=close]')?.focus({preventScroll:true});
}
const sitePick=p=>p.notes || p.figures || p.map!=='none'?'?notes='+p.notes+'&map='+p.map+(p.figures?'&figures=true':''):'';
const siteBody=p=>({preview_digest:p.digest,...(p.notes?{notes:true}:{}),...(p.figures?{figures:true}:{}),...(p.map!=='none'?{map:p.map}:{})});
async function readSite(p) {
  Object.assign(p,{status:null,loading:true,checked:false,published:false,confirm:null,error:'',notice:'',html:'',digest:null});
  paintSite(p);
  try {
    const [status,preview]=await Promise.allSettled([API.get(p.path),API.get(p.path+'/preview'+sitePick(p))]);
    if (!currentSite(p)) return;
    await learningOwner(p.owner);
    if (!currentSite(p)) return;
    if (status.status!=='fulfilled' || !siteStatusOk(status.value)) throw Error();
    p.status=status.value;
    if (preview.status==='rejected' && preview.reason?.status===422) {
      p.error=preview.reason.details?.reason==='figures'?'图解暂时画不出来。可先取消图解，或稍后重试。':p.notes||p.figures?'没有可公开的定稿章节，或内容超过 1 MB。可取消附加内容后重试。':'还没有可公开的定稿章节，请先定稿。';
      return;
    }
    p.html=sitePreviewHtml(preview.value);
    p.digest=preview.value.preview_digest;
    p.count=preview.value.manifest.chapters.length;
    p.drawn=preview.value.manifest.chapters.flatMap(c=>c.sections).flatMap(s=>s.blocks).filter(b=>b.t==='fig').length;
  } catch {
    p.error='无法完整读取公开内容，请重新预览。';
  } finally {
    p.loading=false;
    paintSite(p);
  }
}
async function saveSite(p) {
  const publish=p.confirm==='publish', digest=p.digest;
  if (publish && (!p.checked || !digest || !p.html)) return;
  if (!publish && (!p.status?.live || p.confirm!=='withdraw')) return;
  p.saving=true;p.error=p.notice='';
  paintSite(p);
  try {
    const reply=await stepped(async()=>{
      // A step-up can outlive the reader. Check again on both attempts.
      if (!currentSite(p)) throw Error();
      await learningOwner(p.owner);
      if (!currentSite(p)) throw Error();
      try {
        if (publish) return await API.post(p.path,{...siteBody(p),keep_unsourced:false});
        const current=await API.get(p.path);
        if (!currentSite(p)) throw Error();
        if (!current.live || current.slug!==p.status.slug) throw Object.assign(Error(),{status:409});
        return await API.req('DELETE',p.path+'?slug='+encodeURIComponent(p.status.slug));
      } catch (err) {
        if (!currentSite(p)) throw Error();
        p.stepping=err.code==='step_up_required';
        throw err;
      }
    });
    if (!currentSite(p)) return;
    await learningOwner(p.owner);
    if (!currentSite(p)) return;
    if (publish?(!siteStatusOk(reply) || !reply.live || reply.chapters!==p.count):reply!==null) throw Error();
    p.status=publish?reply:{live:false};
    p.published=publish;
    p.notice=publish?'公开站已发布。':'已撤回发布。';
  } catch (err) {
    if (err.code!=='cancelled') {
      p.status=p.digest=null;p.html='';
      p.error=err.status===409?'公开内容或发布状态已变化，请重新预览并核对。':
        err.status===422?'没有可公开的定稿章节，请重新预览。':'未能确认操作结果，请重新预览以核对发布状态。';
    }
  } finally {
    p.confirm=null;p.saving=p.checked=p.stepping=false;
    paintSite(p);
  }
}
async function exportSite(p) {
  if (!p.checked || !p.digest || !p.html) return;
  const body=siteBody(p);
  p.saving=true;p.error=p.notice='';
  paintSite(p);
  try {
    const file=await stepped(async()=>{
      if (!currentSite(p)) throw Error();
      await learningOwner(p.owner);
      if (!currentSite(p)) throw Error();
      try { return await API.post(p.path+'/export',body) }
      catch (err) { p.stepping=err.code==='step_up_required'; throw err }
    });
    if (!currentSite(p)) return;
    if (!(file instanceof Blob)) throw Error();
    const link=Object.assign(document.createElement('a'),{href:URL.createObjectURL(file),download:'mantle-site.zip'});
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),10000);
    p.notice='已导出静态站。解压后打开 index.html 查看。';
  } catch (err) {
    if (err.code!=='cancelled') {
      if (err.status===409) { p.digest=null;p.html='';p.error='公开内容已变化，请重新预览并核对。'; }
      else p.error='导出失败，请重试。';
    }
  } finally {
    p.saving=p.stepping=false;
    paintSite(p);
  }
}
function openLiveSite(bookId) {
  if (!readerId(bookId) || !activeReader(reader) || reader.book.id!==bookId || S.ws!=='learning' ||
      !document.querySelector('[data-live-book]')) return;
  closeLiveSite(liveSite);
  const box=document.createElement('div');
  box.className='lmodal';box.dataset.liveSite='';
  box.setAttribute('role','dialog');box.setAttribute('aria-modal','true');box.setAttribute('aria-label','公开站');
  const watch=new MutationObserver(()=>{ if (!currentSite(p)) closeLiveSite(p) });
  const p=liveSite={box,watch,reader,book:bookId,owner:LIVE.uid,path:'/v1/learning/books/'+bookId+'/site',
    origin:document.activeElement,saving:false,notes:false,figures:false,map:'none'};
  document.body.appendChild(box);
  watch.observe(document.getElementById('main'),{childList:true,subtree:true});
  box.addEventListener('change',e=>{
    if (e.target.matches('[data-site-notes],[data-site-figures],[data-site-map]') && !p.confirm && !p.saving && !p.loading && currentSite(p)) {
      if (e.target.matches('[data-site-notes]')) p.notes=e.target.checked;
      else if (e.target.matches('[data-site-figures]')) p.figures=e.target.checked;
      else p.map=e.target.value;
      return void readSite(p);
    }
    if (!e.target.matches('[data-site-review]') || p.confirm || p.saving || !currentSite(p)) return;
    p.checked=e.target.checked;
    for (const key of ['publish','export']) p.box.querySelector(`[data-site=${key}]`).disabled=!p.checked;
  });
  box.addEventListener('click',e=>{
    e.stopPropagation();
    if (!currentSite(p) || p.saving) return;
    const btn=e.target.closest('[data-site]');
    if (btn?.disabled) return;
    const act=btn?.dataset.site;
    if (e.target===box || act==='close') return closeLiveSite(p);
    if (p.loading) return;
    if (act==='refresh') return void readSite(p);
    if (act==='commit' && e.detail<=1) return void saveSite(p);
    if (act==='export') return void exportSite(p);
    if (act==='cancel') p.confirm=null;
    else if (act==='publish' && p.checked && p.digest) p.confirm='publish';
    else if (act==='withdraw' && p.status?.live) p.confirm='withdraw';
    else return;
    paintSite(p);
  });
  void readSite(p);
}
document.addEventListener('keydown',e=>{
  const p=liveSite;
  if (!p || !currentSite(p)) return;
  const step=document.getElementById('vstep');
  if (step) {
    if (p.stepping && e.key==='Escape' && !e.isComposing) {
      e.preventDefault();e.stopPropagation();
      step.querySelector('[data-vclose]')?.click();
    }
    return;
  }
  if (e.key==='Escape' && !e.isComposing) {
    e.preventDefault();e.stopPropagation();
    if (!p.saving) closeLiveSite(p);
  }
  if (e.key==='Tab') {
    const controls=p.box.querySelectorAll('button:enabled,input:enabled,select:enabled,a[href],[tabindex="0"]');
    const first=controls[0],last=controls[controls.length-1];
    if (first && (!p.box.contains(document.activeElement) || document.activeElement===(e.shiftKey?first:last))) {
      e.preventDefault();(e.shiftKey?last:first).focus();
    }
  }
},true);
