// Only personal, live files. Attachment references overlap with uploads.
const filters={all:'全部',up:'我上传的',chat:'对话里的'};
const endpoint='/v1/library';
const uuid=v=>typeof v==='string' && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const count=n=>Number.isSafeInteger(n) && n>=0;
const when=v=>typeof v==='string' && Number.isFinite(Date.parse(v));
const stamp=v=>new Date(v).toLocaleString('zh-CN',{hour12:false});
const day=v=>{
  const at=new Date(v),now=new Date(),same=at.getFullYear()===now.getFullYear();
  return at.toLocaleString('zh-CN',{...(same?{}:{year:'numeric'}),month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
};
const bytes=n=>size(n);
const message=e=>({403:'此操作未获授权，请重新打开设置。',404:'文件或范围已不可用。',409:'文件重名或版本有变化，请刷新后核对。',
  413:'超过容量或分块限制。',422:'文件名或上传内容不符合要求。',429:'操作频繁，请稍后再试。',503:'存着它的设备都不在线，等设备上线后再试。'}[e?.status]||'资料库暂不可用，请重试。');
const more=(key,label)=>`<button type="button" class="link small" data-files="${key}">${label}</button>`;

export function mount(root,{cache,active,uid,workspace,API,esc,mgH,ic,LIVE={},uiState,fileMark=()=>''}) {
  const personal='user:'+uid,scope=workspace?.scope_id??personal;
  const dest=!workspace?personal:workspace.hub_id?.startsWith(scope+'/project:')?workspace.hub_id:null;
  const rows=root.querySelector('.mgsk .skbox:last-child')?.outerHTML;
  const waiting=`<div class="mgsk" aria-busy="true"><div aria-hidden="true">${rows||''}</div></div>`;
  let expired=false,totals=null,seq=0,busy=false,filter='all',find='',page,selection,naming=null,versions=[],cursor=null,problem=false;
  const current=()=>!expired && active() && root.isConnected;
  const session=settingsSession(API,uid,current,()=>{
    expired=true;
    root.textContent='登录账号已变化，请重新打开设置。';
  });
  session.invoke=id=>API.post('/v1/devices/'+id+'/invoke',{op:'system.info',args:{},timeout_s:20});
  const $=q=>root.querySelector(q);
  root.innerHTML=mgH('资料库',workspace?esc(workspace.title)+(dest?' · 上传到工作面的群聊项目':' · 这个工作面还没有可以上传的项目'):'个人和各工作面的文件。',
    `<button class="btn primary sm2" type="button" data-files="pick" ${dest?'':'disabled'}>${ic('upload',14)}上传</button><input type="file" hidden multiple aria-label="选择上传文件">`)+
    `<div data-lib-store hidden></div><div class="libbar2"><div class="seg2" role="group" aria-label="筛选">${Object.entries(filters).map(([key,label])=>
      `<button type="button" data-source="${key}">${label}</button>`).join('')}</div>
      <label class="libq">${ic('search',14)}<input type="search" placeholder="按名称搜索" aria-label="搜索文件" maxlength="200" autocomplete="off"></label><small class="muted num" data-lib-total></small></div>
    <p class="small libnote" role="status"></p><div data-lib-list></div>`;
  const store=storageView({LIVE,esc,ic,session,active:current,moved:drawStore,settled(){
    if (page && !busy && !$('.libnote button') && !naming && !selection && page.items.length<=50) void load(false,$('[role=status].libnote')?.textContent||'',true);
  }});
  function drawStore() {
    const box=$('[data-lib-store]');
    if (!box || !current()) return;
    const html=workspace?'':store.html(),had=box.contains(document.activeElement)&&document.activeElement.dataset;
    if (html!==box.dataset.html) {
      box.innerHTML=html;box.dataset.html='';box.hidden=!html;
      if (had) for (const key of ['stOn','stGb','stCache','stCopies','st']) if (key in had) {
        const at=[...box.querySelectorAll('input,button')].find(el=>el.dataset[key]===had[key]&&el.dataset.i===had.i);
        if (at) {at.focus({preventScroll:true});break}
      }
    }
    if (page&&!naming) drawList();
  }
  const inScope=id=>typeof id==='string' && (id===scope || id.startsWith(scope+'/'));
  const valid=r=>uuid(r?.id) && inScope(r.scope_id) && uuid(r.version_id) && when(r.updated_at) &&
    typeof r.path==='string' && count(r.size) && count(r.conversation_count) && typeof r.uploaded==='boolean' &&
    typeof r.cached==='boolean' && Array.isArray(r.devices) && r.devices.every(uuid) &&
    (filter!=='up' || r.uploaded) && (filter!=='chat' || r.conversation_count>0);
  // Newest first, for files and for versions.
  const shown=(list,next)=>Array.isArray(list) && list.length<=50 && list.every((r,i)=>uuid(r?.id) && (!i || list[i-1].id>r.id)) &&
    (next===null || uuid(next) && list.at(-1)?.id===next);
  const title=row=>row.path.split(' / ').at(-1);
  const away=row=>!row.cached && !row.devices.some(store.online);
  function places(row) {
    if (!row.devices.length) return `<small class="muted">${row.cached?'云服务器':'找不到了'}</small>`;
    return row.devices.map(id=>LIVE.dev(id,store.name(id),!store.online(id))).join('')+
      (row.cached?`<span class="dvt stcloud" title="云端也留着一份，打开更快">${ic('globe',12)}缓存</span>`:'');
  }
  function details(row) {
    return `<tr class="libmore"><td colspan="5"><b>历史版本</b>
      ${versions.map(v=>`<div class="libver"><span><b class="num">${stamp(v.created_at)}</b>${v.id===row.version_id?'<span class="pill2 done">当前</span>':''}
        <small class="muted">${bytes(v.size)}${v.message?' · '+esc(v.message):''}</small></span>
        <a class="link small" href="${endpoint}/${row.id}/content?version=${v.id}" download>下载此版本</a></div>`).join('')}
      ${cursor?more('older','更早版本'):''}</td></tr>`;
  }
  function file(row) {
    const source=[row.path.split(' / ').slice(0,-1).join(' / '),row.conversation_count?row.conversation_count+' 个对话在用':row.uploaded?'我上传的':''].filter(Boolean).join(' · ')||'资料库';
    const name=esc(title(row)),off=away(row);
    return `<tr data-row="${row.id}" class="${row===selection?'on':''}${off?' off':''}"><th scope="row">${naming===row?`<form class="libname" data-name="${row.id}"><input class="field" name="name" value="${name}" maxlength="200" required aria-label="新名称" autocomplete="off"><button class="btn primary sm2">保存</button><button type="button" class="btn sm2" data-files="unname">取消</button></form>`:
      `<button type="button" class="libf" data-open="${row.id}" title="${off?'存着它的设备都不在线':'预览'}">${fileMark(row.path)}<span><b title="${esc(row.path)}">${name}</b><small class="muted">${off?'设备离线，暂时打不开':esc(source)}<span class="libs"> · ${bytes(row.size)}</span></small></span></button>`}</th>
      <td class="libp"><div>${places(row)}</div></td><td class="libt small muted num">${day(row.updated_at)}</td><td class="r num small">${bytes(row.size)}</td>
      <td class="liba"><button type="button" class="iconbtn sm" data-download="${row.id}" aria-label="下载 ${name}" title="下载">${ic('download',15)}</button>
        <button type="button" class="iconbtn sm" data-menu="${row.id}" aria-haspopup="menu" aria-label="${name} 的更多操作" title="更多"><b aria-hidden="true">⋯</b></button></td></tr>${row===selection?details(row):''}`;
  }
  const blank=()=>`<div class="libnone">${find?'没有找到「'+esc(find)+'」。':filter==='chat'?'还没有在对话里用过文件。':'还没有文件。'}${dest&&filter!=='chat'&&!find?'<small class="muted">把文件拖到这里，或点右上角「上传」。</small>':''}</div>`;
  function drawList() {
    const box=$('[data-lib-list]');
    if (!box) return;
    box.innerHTML=!page?(problem?`<div class="libnone">${more('retry','重新读取')}</div>`:waiting):!page.items.length?blank():`<div class="libbox"><table class="libtab"><thead><tr>
      <th scope="col">名称</th><th scope="col" class="libp">存放</th><th scope="col" class="libt">更新时间</th><th scope="col" class="r">大小</th><th scope="col"><span class="sr-only">操作</span></th></tr></thead>
      <tbody>${page.items.map(file).join('')}</tbody></table></div>${page.next_cursor?`<div class="libnext">${more('next','加载更多')}</div>`:''}`;
  }
  function render(note='') {
    if (!$('[data-lib-list]')) return;
    for (const b of root.querySelectorAll('[data-source]')) b.setAttribute('aria-pressed',String(b.dataset.source===filter));
    $('[data-lib-total]').textContent=!totals?'':`${totals.files} 个文件 · ${bytes(workspace?totals.size:totals.stored)}${workspace?'':' / '+bytes(totals.quota)}`;
    say(note);
    drawList();
  }
  function say(note) {
    if (current()) $('[role=status].libnote').textContent=note;
  }
  async function load(append=false,note='',force=true) {
    const id=++seq,start=append?page?.next_cursor:null;
    const params=new URLSearchParams({source:filter,limit:'50'});
    if (workspace) params.set('workspace_id',workspace.id);
    if (find) params.set('search',find);
    if (start) params.set('cursor',start);
    const path=endpoint+'/overview?'+params;
    problem=false;naming=null;
    if (!append) {selection=null;if (!cache.has(path)&&!page) render()}
    const paint=data=>{
      if (!current() || seq!==id) return;
      if (data?.workspace_id!==(workspace?.id??null) || data.source!==filter ||
        !count(data.files) || !count(data.size) || !count(data.attachments) || data.attachments>data.files ||
        (workspace?(data.stored!==null || data.quota!==null):(!count(data.stored)||!count(data.quota))) ||
        !shown(data.items,data.next_cursor) || !data.items.every(r=>valid(r)&&(!start || r.id<start))) throw Error();
      page={...data,items:append?[...page.items,...data.items]:data.items};
      totals=page;
      render(note);
    };
    try {
      if (append || find) paint(await session.get(path));
      else await cache.swr(path,()=>session.get(path),paint,{force,root,active:()=>current() && seq===id,verify:session.verify});
    } catch(e) {
      if (current() && seq===id) {if (!append) {page=totals=null;problem=true}render([note,message(e)].filter(Boolean).join(' '))}
    }
  }
  async function expand(row,older=false) {
    const id=++seq,start=older?cursor:null;
    if (selection===row && !older) {selection=null;render();return}
    say('正在读取版本…');
    try {
      const data=await session.get(endpoint+'/'+row.id+'/versions?limit=50'+(start?'&cursor='+start:''));
      if (!current() || seq!==id) return;
      if (!shown(data.items,data.next_cursor) || !data.items.every(v=>v.item_id===row.id &&
        (!start || v.id<start) && when(v.created_at) && count(v.size) && typeof v.message==='string')) throw Error();
      if (!older && data.items[0]?.id!==row.version_id) return load(false,'文件已更新，请再次查看详情。');
      versions=older?[...versions,...data.items]:data.items;
      selection=row;
      cursor=data.next_cursor;
      render();
    } catch(e) {
      if (current() && id===seq) {selection=null;render(message(e))}
    }
  }
  // One change to one file: read its version first, so a change made elsewhere is not overwritten.
  async function change(row,send,done) {
    if (busy) return;
    busy=true;
    const id=++seq,mine=()=>current() && id===seq;
    let note;
    try {
      const now=await session.get(endpoint+'/'+row.id);
      if (now?.id!==row.id || !count(now.version)) throw Error();
      await send(now,mine);
      note=done;
    } catch(e) {note=message(e)}
    busy=false;
    if (current()) await load(false,note);
  }
  const rename=(row,name)=>change(row,(now,mine)=>session.write('PATCH',endpoint+'/'+row.id,{version:now.version,name},mine),'已改名为 '+name);
  async function trash(row) {
    let last=null;
    await change(row,async(now,mine)=>{
      await session.write('DELETE',endpoint+'/'+row.id+'?version='+now.version,undefined,mine);
      last={version:now.version+1,parent_id:now.parent_id??null};
    },'已删除 '+title(row)+'，30 天内可以恢复。');
    if (!last || !current()) return;
    const back=Object.assign(document.createElement('button'),{type:'button',className:'link small',textContent:'撤销'});
    back.onclick=async()=>{
      if (busy) return;
      let note='已恢复 '+title(row);
      busy=true;
      try {await session.write('POST',endpoint+'/'+row.id+'/restore',last,current)} catch(e) {note=message(e)}
      busy=false;
      if (current()) await load(false,note);
    };
    $('[role=status].libnote').append(' ',back);
  }
  async function reveal(row) {
    try {
      const copies=await session.get(endpoint+'/'+row.id+'/copies');
      const near=copies.find(c=>store.online(c.device_id))||copies[0];
      if (!near) return say('这个文件还没有存到设备上。');
      document.querySelector('#mgmt [data-act="mClose"]')?.click();
      void LIVE.files(near.device_id,near.path);
    } catch(e) {say(message(e))}
  }
  const save=id=>{
    const link=Object.assign(document.createElement('a'),{href:endpoint+'/'+id+'/content',download:''});
    document.body.append(link);link.click();link.remove();
  };
  const preview=row=>void openLibraryFile({API,esc,ic,fileMark,uiState,row,name:title(row)}).catch(()=>say('预览没有加载出来，请重试。'));
  function menu(row,left,top) {
    document.getElementById('libmenu')?.remove();
    const off=away(row);
    const acts=[['eye','预览',()=>preview(row),off],['download','下载',()=>save(row.id),off],['clock',selection===row?'收起历史版本':'历史版本',()=>void expand(row)],
      ['folder','在设备上打开所在文件夹',()=>void reveal(row),!row.devices.some(store.online)],['pen','重命名',()=>{naming=row;drawList();const f=$('[data-name] input');f.focus();f.setSelectionRange(0,Math.max(0,f.value.lastIndexOf('.'))||f.value.length)}],
      ['x','删除',()=>void trash(row)]];
    const box=Object.assign(document.createElement('div'),{id:'libmenu',className:'sdmenu'});
    box.setAttribute('role','menu');
    box.innerHTML=acts.map(([icon,label,,no],i)=>`<button type="button" role="menuitem" data-i="${i}"${no?' disabled':''}>${ic(icon,15)}${label}</button>`).join('');
    document.body.append(box);
    box.style.left=Math.max(8,Math.min(left,innerWidth-box.offsetWidth-8))+'px';
    box.style.top=Math.max(8,Math.min(top,innerHeight-box.offsetHeight-8))+'px';
    const close=()=>{box.remove();removeEventListener('pointerdown',out,true)};
    const out=e=>{if (!box.contains(e.target)) close()};
    addEventListener('pointerdown',out,true);
    box.onclick=e=>{const b=e.target.closest('[data-i]');if (b) {close();acts[+b.dataset.i][2]()}};
    box.onkeydown=e=>{
      const list=[...box.querySelectorAll('button:not(:disabled)')],i=list.indexOf(document.activeElement);
      if (e.key==='Escape') {e.stopPropagation();close();root.querySelector(`[data-menu="${row.id}"]`)?.focus()}
      else if (e.key==='ArrowDown'||e.key==='ArrowUp') {e.preventDefault();list.at((i+(e.key==='ArrowDown'?1:-1))%list.length).focus()}
    };
    box.querySelector('button:not(:disabled)')?.focus();
  }
  async function upload(file) {
    if (busy || !file || !current() || !dest) return;
    busy=true;
    const id=++seq,valid=()=>current() && id===seq;
    let uploadId,completing=false;
    const controller=new AbortController();
    const cancel=document.createElement('button');
    cancel.type='button';cancel.className='link small';cancel.textContent='取消上传';
    cancel.onclick=()=>controller.abort();
    root.querySelectorAll('button:not(:disabled)').forEach(b=>{b.disabled=true;b.dataset.locked='1'});
    $('[role=status].libnote').after(cancel);
    say('正在准备上传…');
    try {
      const u=await session.write('POST','/v1/uploads',{scope_id:dest,name:file.name,size:file.size},valid);
      if (!uuid(u?.id) || u.scope_id!==dest || u.item_id!==null || u.completed_id!==null ||
          u.size!==file.size || !count(u.part_size) || !u.part_size || u.part_size>8*1024*1024) throw Error();
      uploadId=u.id;
      const path='/v1/uploads/'+u.id;
      for (let offset=0,n=1;offset<file.size;offset+=u.part_size,n++) {
        const end=Math.min(offset+u.part_size,file.size);
        await session.verify();
        const csrf=await API.session();
        if (!valid() || controller.signal.aborted) throw Error();
        const response=await fetch(path+'/parts/'+n,{method:'PUT',credentials:'same-origin',redirect:'error',
          signal:controller.signal,headers:{'Content-Type':'application/octet-stream','X-CSRF-Token':csrf},
          body:file.slice(offset,end)});
        if (!response.ok) throw Object.assign(Error(),{status:response.status});
        const stored=await response.json();
        if (stored.number!==n || !/^[a-f0-9]{64}$/.test(stored.sha256)) throw Error();
        say('上传中 · '+Math.floor(end/file.size*100)+'%');
      }
      if (controller.signal.aborted) throw Error();
      completing=true;
      cancel.remove();
      say('正在保存…');
      const saved=await session.write('POST',path+'/complete',{},valid);
      if (!uuid(saved?.id) || saved.scope_id!==dest || !uuid(saved.current_version_id)) throw Error();
      if (valid()) {
        filter='all';find='';$('.libq input').value='';
        await load(false,'已上传 '+file.name);
        void store.load().catch(()=>{});
        return true;
      }
    } catch(e) {
      if (valid() && uploadId && !completing) {
        try {await session.write('DELETE','/v1/uploads/'+uploadId,undefined,valid)}
        catch {say('上传中断，未完成的分块将自动过期。');return}
      }
      if (valid()) say(controller.signal.aborted?'已取消上传。':completing&&!e?.status?
        '未确认保存结果，请重新打开资料库核对。':message(e));
    } finally {
      busy=false;
      cancel.remove();
      root.querySelectorAll('[data-locked]').forEach(b=>{b.disabled=false;delete b.dataset.locked});
    }
  }
  let typing=0;
  root.oninput=e=>{
    if (e.target.type!=='search') return;
    clearTimeout(typing);
    typing=setTimeout(()=>{if (current() && !busy) {find=e.target.value.trim();void load(false,'',false)}},250);
  };
  root.onsubmit=e=>{
    e.preventDefault();
    if ('stForm' in e.target.dataset) return store.submit();
    const row=naming,name=e.target.elements.name?.value.trim();
    if (!row||!name) return;
    naming=null;
    if (name===title(row)) drawList(); else void rename(row,name);
  };
  root.oncontextmenu=e=>{
    const id=e.target.closest('[data-row]')?.dataset.row,row=page?.items.find(r=>r.id===id);
    if (!row || busy || e.shiftKey || e.target.closest('input')) return;
    e.preventDefault();
    menu(row,e.clientX||e.target.getBoundingClientRect().left,e.clientY||e.target.getBoundingClientRect().bottom);
  };
  root.onchange=e=>{
    if (e.target.closest('[data-st-form]')) return void store.change(e.target);
    if (e.target.type!=='file') return;
    const files=[...e.target.files||[]];e.target.value='';
    void uploadAll(files);
  };
  // One after another: a later file waits for the list the earlier one refreshes.
  async function uploadAll(files) {
    let done=0;
    for (const file of files) {
      if (!await upload(file)) return;
      done++;
    }
    if (done>1) say('已上传 '+done+' 个文件');
  }
  const dragged=e=>dest && !busy && current() && [...e.dataTransfer?.types||[]].includes('Files');
  root.ondragover=e=>{if (dragged(e)) {e.preventDefault();root.classList.add('dropping')}};
  root.ondragleave=e=>{if (!root.contains(e.relatedTarget)) root.classList.remove('dropping')};
  root.ondrop=e=>{
    root.classList.remove('dropping');
    if (!dragged(e)) return;
    e.preventDefault();
    void uploadAll([...e.dataTransfer.files]);
  };
  root.onclick=e=>{
    const b=e.target.closest('button');
    if (!b || b.disabled || busy || !current()) return;
    if (b.closest('[data-lib-store]')) return void store.click(b);
    const key=b.dataset.files,f=b.dataset.source,row=page?.items.find(r=>r.id===(b.dataset.open||b.dataset.menu));
    if (uuid(b.dataset.download)) return save(b.dataset.download);
    if (row && b.dataset.open) return preview(row);
    if (row) {const r=b.getBoundingClientRect();return menu(row,r.right-220,r.bottom+4)}
    if (['all','up','chat'].includes(f)) {filter=f;void load(false,'',false);return}
    if (key==='pick') root.querySelector('input[type=file]').click();
    else if (key==='retry') void load();
    else if (key==='unname') {naming=null;drawList()}
    else if (key==='next' && page?.next_cursor) void load(true);
    else if (key==='older' && selection && cursor) void expand(selection,true);
  };
  // Copies are made in the background: follow them while the page is open.
  (async function follow() {
    try {await store.load()} catch {/* The files are still listed. */}
    setTimeout(()=>{if (current()) {if (store.open || document.hidden) setTimeout(follow,20000); else void follow()}},20000);
  })();
  return load(false,'',false);
}
