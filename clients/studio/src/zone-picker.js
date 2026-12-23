// A time zone is found by city, country name or offset, in Chinese or English. The build puts this text behind channels.js.
const ZONE_CITY={'Asia/Shanghai':'北京、上海','Asia/Hong_Kong':'香港','Asia/Macau':'澳门','Asia/Taipei':'台北','Asia/Tokyo':'东京','Asia/Seoul':'首尔','Asia/Singapore':'新加坡','Asia/Bangkok':'曼谷',
  'Asia/Kolkata':'新德里、孟买','Asia/Calcutta':'新德里、孟买','Asia/Dubai':'迪拜','Asia/Urumqi':'乌鲁木齐','Europe/London':'伦敦','Europe/Paris':'巴黎','Europe/Berlin':'柏林','Europe/Zurich':'苏黎世','Europe/Amsterdam':'阿姆斯特丹','Europe/Moscow':'莫斯科',
  'America/New_York':'纽约、波士顿','America/Chicago':'芝加哥','America/Denver':'丹佛','America/Los_Angeles':'洛杉矶、旧金山','America/Toronto':'多伦多','America/Vancouver':'温哥华','America/Sao_Paulo':'圣保罗','Australia/Sydney':'悉尼','Australia/Melbourne':'墨尔本','Pacific/Auckland':'奥克兰','UTC':'世界标准时间'};
const zoneHere=()=>Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
const zonePart=(zone,style,locale='zh-CN')=>{try {return new Intl.DateTimeFormat(locale,{timeZone:zone,timeZoneName:style}).formatToParts(new Date()).find(p=>p.type==='timeZoneName')?.value||''} catch {return ''}};
const zoneOffset=zone=>(zonePart(zone,'shortOffset','en-US')||'GMT').replace('GMT','UTC');
const zoneCity=zone=>ZONE_CITY[zone] || zone.split('/').at(-1).replaceAll('_',' ');
const zoneClock=zone=>{try {return new Intl.DateTimeFormat('zh-CN',{timeZone:zone,hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date())} catch {return ''}};
let zoneRows=null;
function zoneList() {
  if (zoneRows) return zoneRows;
  const all=new Set([zoneHere(),...Object.keys(ZONE_CITY).filter(z=>z!=='Asia/Calcutta'),...(Intl.supportedValuesOf?.('timeZone')||[])]);
  return zoneRows=[...all].map(zone=>({zone,city:zoneCity(zone),offset:zoneOffset(zone),find:''}));
}
const zoneField=(value,esc,name='zone')=>`<div class="tzp"><input type="hidden" name="${name}" value="${esc(value)}">
  <button type="button" class="field" data-tz aria-haspopup="listbox" aria-expanded="false" aria-label="时区：${esc(zoneCity(value))}"><b>${esc(zoneCity(value))}</b><small>${esc(zoneOffset(value))}</small></button></div>`;
function zonePicker(root,esc) {
  let box=null, shown=[], at=0;
  const close=focus=>{if(!box)return;const b=box.parentElement?.querySelector('[data-tz]');box.remove();box=null;b?.setAttribute('aria-expanded','false');if(focus)b?.focus()};
  function paint() {
    const words=box.querySelector('input').value.trim().toLowerCase().replace(/^gmt/,'utc').split(/\s+/).filter(Boolean), now=box.parentElement.querySelector('[type=hidden]').value;
    const rows=zoneList();
    if (words.length) for (const r of rows) r.find ||= [r.zone.replaceAll('_',' '),r.city,r.offset,zonePart(r.zone,'long')].join(' ').toLowerCase();
    shown=(words.length?rows.filter(r=>words.every(w=>r.find.includes(w))):[rows.find(r=>r.zone===now),...rows.filter(r=>r.zone!==now)].filter(Boolean)).slice(0,60);
    at=Math.min(at,Math.max(0,shown.length-1));
    box.querySelector('[role=listbox]').innerHTML=shown.map((r,i)=>`<button type="button" role="option" tabindex="-1" id="tzo${i}" data-zone="${esc(r.zone)}" aria-selected="${i===at}"><b>${esc(r.city)}</b><small>${esc(r.zone===zoneHere()?'这台电脑':r.zone)}</small><em>${esc(r.offset)} · ${esc(zoneClock(r.zone))}</em></button>`).join('')||'<p class="small muted">没有找到，换个城市名试试。</p>';
    box.querySelector('input').setAttribute('aria-activedescendant',shown.length?'tzo'+at:'');
    box.querySelector('[aria-selected=true]')?.scrollIntoView?.({block:'nearest'});
  }
  function pick(zone) {
    const hidden=box.parentElement.querySelector('[type=hidden]'), changed=hidden.value!==zone, wrap=box.parentElement;
    hidden.value=zone;close();
    const b=wrap.querySelector('[data-tz]');b.innerHTML=`<b>${esc(zoneCity(zone))}</b><small>${esc(zoneOffset(zone))}</small>`;b.setAttribute('aria-label','时区：'+zoneCity(zone));b.focus();
    if (changed) hidden.dispatchEvent(new (root.ownerDocument.defaultView.Event)('change',{bubbles:true}));
  }
  root.addEventListener('click',event=>{
    const row=event.target.closest('[data-zone]'), b=event.target.closest('[data-tz]');
    if (row) return pick(row.dataset.zone);
    if (!b) {if (box && !box.contains(event.target)) close();return}
    if (box?.parentElement===b.parentElement) return close();
    close();
    box=root.ownerDocument.createElement('div');box.className='tzbox';
    box.innerHTML='<input class="field" role="combobox" aria-expanded="true" aria-label="搜索时区" placeholder="搜城市或 UTC+8" autocomplete="off" spellcheck="false"><div role="listbox" aria-label="时区"></div>';
    b.parentElement.append(box);b.setAttribute('aria-expanded','true');at=0;paint();box.querySelector('input').focus();
  });
  root.addEventListener('input',event=>{if(box?.contains(event.target)){event.stopPropagation();at=0;paint()}});
  root.addEventListener('change',event=>{if(box?.contains(event.target)) event.stopImmediatePropagation()},true);
  root.addEventListener('keydown',event=>{
    if (!box?.contains(event.target)) return;
    if (event.key==='ArrowDown'||event.key==='ArrowUp') {event.preventDefault();at=(at+(event.key==='ArrowDown'?1:shown.length-1))%(shown.length||1);paint()}
    else if (event.key==='Enter') {event.preventDefault();if(shown[at]) pick(shown[at].zone)}
    else if (event.key==='Tab') close();
  });
  // Escape closes the list even when a save in progress has taken the focus away from it.
  root.ownerDocument.addEventListener('keydown',event=>{
    if (event.key!=='Escape' || !box?.isConnected) return;
    event.preventDefault();event.stopPropagation();close(true);
  },true);
  root.ownerDocument.addEventListener('pointerdown',event=>{if(box && !box.parentElement.contains(event.target)) close()});
}
