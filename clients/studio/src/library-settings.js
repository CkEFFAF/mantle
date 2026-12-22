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
const bytes=n=>{
  const exp=n?Math.min(Math.floor(Math.log(n)/Math.log(1024)),4):0;
  return Number((n/1024**exp).toFixed(2))+' '+['B','KB','MB','GB','TB'][exp];
};
const message=e=>({403:'此操作未获授权，请重新打开设置。',404:'文件或范围已不可用。',409:'文件重名或版本有变化，请刷新后核对。',
  413:'超过容量或分块限制。',422:'文件名或上传内容不符合要求。',429:'操作频繁，请稍后再试。'}[e?.status]||'资料库暂不可用，请重试。');
const more=(key,label)=>`<button type="button" class="link small" data-files="${key}">${label}</button>`;

export function mount(root,{cache,active,uid,workspace,API,esc,mgH,ic,fileMark=()=>''}) {
  const personal='user:'+uid,scope=workspace?.scope_id??personal;
  const dest=!workspace?personal:workspace.hub_id?.startsWith(scope+'/project:')?workspace.hub_id:null;
  const rows=root.querySelector('.mgsk .skbox:last-child')?.outerHTML;
  const waiting=`<div class="mgsk" aria-busy="true"><div aria-hidden="true">${rows||''}</div></div>`;
  let expired=false,totals=null,seq=0,busy=false,filter='all',page,selection,versions=[],cursor=null;
  const current=()=>!expired && active() && root.isConnected;
  const session=settingsSession(API,uid,current,()=>{
    expired=true;
    root.textContent='登录账号已变化，请重新打开设置。';
  });
  const inScope=id=>typeof id==='string' && (id===scope || id.startsWith(scope+'/'));
  const valid=r=>uuid(r?.id) && inScope(r.scope_id) && uuid(r.version_id) && when(r.updated_at) &&
    typeof r.path==='string' && count(r.size) && count(r.conversation_count) && typeof r.uploaded==='boolean' &&
    (filter!=='up' || r.uploaded) && (filter!=='chat' || r.conversation_count>0);
  const shown=(list,prior,next)=>Array.isArray(list) && list.length<=50 &&
    list.every((r,i)=>uuid(r?.id) && (!i || (prior?list[i-1].id>r.id:list[i-1].id<r.id))) &&
    (next===null || uuid(next) && list.at(-1)?.id===next);
  function stats() {
    const page=totals,part=!workspace && page.quota?Math.min(100,page.stored/page.quota*100):0;
    return `<div class="libsum"><div class="libuse"><span><b class="num">${bytes(workspace?page.size:page.stored)}</b>
        <small class="muted">${workspace?'文件大小':'已用，共 '+bytes(page.quota)}</small></span>
      ${workspace?'':`<div class="libbar${part>=90?' full':''}"><i style="width:${Math.max(part,page.stored?0.5:0).toFixed(1)}%"></i></div>`}</div>
      ${[['文件',page.files],['对话附件',page.attachments]].map(([name,value])=>`<span class="libn"><b class="num">${value}</b><small class="muted">${name}</small></span>`).join('')}</div>`;
  }
  function details(row) {
    return `<tr class="libmore"><td colspan="4"><b>历史版本</b>
      ${versions.map(v=>`<div class="libver"><span><b class="num">${stamp(v.created_at)}</b>${v.id===row.version_id?'<span class="pill2 done">当前</span>':''}
        <small class="muted">${bytes(v.size)}${v.message?' · '+esc(v.message):''}</small></span>
        <a class="link small" href="${endpoint}/${row.id}/content?version=${v.id}" download>下载此版本</a></div>`).join('')}
      ${cursor?more('older','更早版本'):''}</td></tr>`;
  }
  function file(row) {
    const source=[row.uploaded?'我上传的':'',row.conversation_count?row.conversation_count+' 个对话在用':''].filter(Boolean).join(' · ')||'资料库';
    const name=esc(row.path);
    return `<tr class="${row===selection?'on':''}"><th scope="row"><div class="libf">${fileMark(row.path)}<span><b title="${name}">${name}</b><small class="muted">${source}<span class="libs"> · ${bytes(row.size)}</span></small></span></div></th>
      <td class="libt small muted num">${day(row.updated_at)}</td><td class="r num small">${bytes(row.size)}</td>
      <td class="liba"><button type="button" class="iconbtn sm" data-download="${row.id}" aria-label="下载 ${name}" title="下载">${ic('download',15)}</button>
        <button type="button" class="iconbtn sm" data-files="${row.id}" aria-expanded="${row===selection}" aria-label="${name} 的历史版本" title="历史版本">${ic('clock',15)}</button></td></tr>${row===selection?details(row):''}`;
  }
  const blank=()=>`<div class="libnone">${filter==='chat'?'还没有在对话里用过文件。':'还没有文件。'}${dest&&filter!=='chat'?'<small class="muted">把文件拖到这里，或点右上角「上传」。</small>':''}</div>`;
  function render(note='') {
    const description=workspace?esc(workspace.title)+(dest?' · 上传到工作面的群聊项目':' · 这个工作面还没有可以上传的项目'):
      '个人和各工作面的文件。空间包含历史版本。';
    root.innerHTML=mgH('资料库',description,`<button class="btn primary sm2" type="button" data-files="pick" ${dest?'':'disabled'}>
      ${ic('upload',14)}上传</button><input type="file" hidden multiple aria-label="选择上传文件">`)+
      `<p class="small muted libnote" role="status">${esc(note)}</p>`+(totals?stats():'')+
      `<div class="seg2" role="group" aria-label="筛选">${Object.entries(filters).map(([key,label])=>
        `<button type="button" data-source="${key}" aria-pressed="${filter===key}">${label}</button>`).join('')}</div>`+
      (!page && !note?waiting:!page?`<div class="libnone">${more('retry','重新读取')}</div>`:!page.items.length?blank():`<div class="libbox"><table class="libtab"><thead><tr>
        <th scope="col">名称</th><th scope="col" class="libt">更新时间</th><th scope="col" class="r">大小</th><th scope="col"><span class="sr-only">操作</span></th></tr></thead>
        <tbody>${page.items.map(file).join('')}</tbody></table></div>
        ${page.next_cursor?`<div class="libnext">${more('next','加载更多')}</div>`:''}`);
  }
  function say(note) {
    if (current()) root.querySelector('[role=status]').textContent=note;
  }
  async function load(append=false,note='',force=true) {
    const id=++seq,start=append?page?.next_cursor:null;
    const params=new URLSearchParams({source:filter,limit:'50'});
    if (workspace) params.set('workspace_id',workspace.id);
    if (start) params.set('cursor',start);
    const path=endpoint+'/overview?'+params;
    if (!append) {selection=null;if (!cache.has(path)) {page=null;render()}}
    const paint=data=>{
      if (!current() || seq!==id) return;
      if (data?.workspace_id!==(workspace?.id??null) || data.source!==filter ||
        !count(data.files) || !count(data.size) || !count(data.attachments) || data.attachments>data.files ||
        (workspace?(data.stored!==null || data.quota!==null):(!count(data.stored)||!count(data.quota))) ||
        !shown(data.items,false,data.next_cursor) || !data.items.every(r=>valid(r)&&(!start || r.id>start))) throw Error();
      page={...data,items:append?[...page.items,...data.items]:data.items};
      totals=page;
      render(note);
    };
    try {
      if (append) paint(await session.get(path));
      else await cache.swr(path,()=>session.get(path),paint,{force,root,active:()=>current() && seq===id,verify:session.verify});
    } catch(e) {
      if (current() && seq===id) {totals=page&&totals;render([note,message(e)].filter(Boolean).join(' '))}
    }
  }
  async function expand(row,older=false) {
    const id=++seq,start=older?cursor:null;
    if (selection===row && !older) {selection=null;render();return}
    say('正在读取版本…');
    try {
      const data=await session.get(endpoint+'/'+row.id+'/versions?limit=50'+(start?'&cursor='+start:''));
      if (!current() || seq!==id) return;
      if (!shown(data.items,true,data.next_cursor) || !data.items.every(v=>v.item_id===row.id &&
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
    root.querySelector('[role=status]').after(cancel);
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
        filter='all';
        await load(false,'已上传 '+file.name);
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
  root.onchange=e=>{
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
    const key=b.dataset.files,f=b.dataset.source;
    if (uuid(b.dataset.download)) {
      const link=Object.assign(document.createElement('a'),{href:endpoint+'/'+b.dataset.download+'/content',download:''});
      document.body.append(link);link.click();link.remove();
      return;
    }
    if (['all','up','chat'].includes(f)) {filter=f;void load(false,'',false);return}
    if (key==='pick') root.querySelector('input[type=file]').click();
    else if (key==='retry') void load();
    else if (key==='next' && page?.next_cursor) void load(true);
    else if (key==='older' && selection && cursor) void expand(selection,true);
    else if (uuid(key)) {
      const row=page?.items.find(r=>r.id===key);
      if (row) void expand(row);
    }
  };
  return load(false,'',false);
}
