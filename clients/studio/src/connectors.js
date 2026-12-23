const base='/v1/connectors';
const statusLabels={ok:'正常',auth_required:'认证失败',unreachable:'无法连接',disabled:'未启用'};
const actions=[
  ['', '选择动作类别'],['read','读取'],['record.write','写入记录'],['external.send','对外发送'],
  ['files.write','写入文件'],['spend','支出'],['delete','删除'],
];
const decisions=[['','默认'],['allow','允许'],['ask','询问'],['deny','禁止']];
const dateLabel=value=>value && Number.isFinite(Date.parse(value))?new Date(value).toLocaleString('zh-CN'):'—';
const isId=value=>typeof value==='string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
const isRef=value=>typeof value==='string' && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(value);
const path=id=>base+'/'+encodeURIComponent(id);
const status=value=>Object.hasOwn(statusLabels,value)?statusLabels[value]:'未知状态';
const option=(value,label,current,esc)=>`<option value="${esc(value)}" ${value===current?'selected':''}>${esc(label)}</option>`;

function parseConnector(value,expected) {
  const validEndpoint=value?.transport==='device_stdio' ?
    isId(value.device_id) && isRef(value.command_ref) && value.url==null && value.auth_kind==='none' :
    value?.transport==='http' && typeof value.url==='string' && ['none','bearer'].includes(value.auth_kind);
  if (!isId(value?.id) || (expected && expected!==value.id) || !Number.isSafeInteger(value.version) ||
      value.version<1 || !validEndpoint || typeof value.name!=='string' ||
      !Object.hasOwn(statusLabels,value.status) || !Array.isArray(value.workspaces) ||
      !value.workspaces.every(isId) || !Array.isArray(value.tools) ||
      !value.tools.every(tool=>typeof tool.name==='string' && typeof tool.description==='string' &&
        /^[0-9a-f]{64}$/.test(tool.input_schema_hash)) ||
      !value.tool_policy || !value.suggestions) throw Error();
  return value;
}

export function mount(root,{cache,ws,active,API,spaces,esc,ic,mgH,sgroup,srow}) {
  const workspaces=Object.values(spaces||{}).filter(row=>isId(row.id));
  const workspaceId=spaces?.[ws]?.id;
  let rows=null, detail=null, changes=null, adding=false, busy=false, confirmDelete=false;
  let local=false, pendingLocal=null;
  const devices=new Map();
  let notice='', error='';
  const button=(label,action,classes='',extra='')=>
    `<button type="button" class="btn sm2 ${classes}" data-connector-action="${action}" ${busy?'disabled':''} ${extra}>${label}</button>`;
  const workspaceOptions=(ids)=>workspaces.map(row=>
    `<label class="small"><input type="checkbox" name="workspace" value="${esc(row.id)}" ${ids.includes(row.id)?'checked':''}> ${esc(row.title)}</label>`).join(' ') ||
    '<span class="small muted">暂无工作面</span>';
  const workspacesFrom=form=>new FormData(form).getAll('workspace');
  const support='先确认工具策略，再到 Bot 的「能力与权限」授权。';
  const unacknowledged=()=>changes?.filter(change=>!change.acknowledged) || [];

  function renderList() {
    if (!rows) return '';
    const visible=ws==='all'?rows:rows.filter(row=>row.workspaces.includes(workspaceId));
    return `<div class="tablewrap sgbox"><table class="ptab stab">
      <thead><tr><th scope="col">连接器</th><th scope="col">方式</th><th scope="col" class="r">工具</th>
        <th scope="col">工作面</th><th scope="col">最近</th><th scope="col">状态</th></tr></thead>
      <tbody>${visible.map(row=>`<tr><th scope="row"><button type="button" class="link" data-connector-action="open"
        data-id="${esc(row.id)}" ${busy?'disabled':''}>${esc(row.name)}</button></th>
        <td class="small" data-l="方式">${row.transport==='device_stdio'?'设备 · '+esc(row.command_ref):'远程 · '+(row.auth_kind==='bearer'?'Bearer':'无认证')}</td><td class="r num" data-l="工具">${row.tools.length}</td>
        <td class="small" data-l="工作面">${row.workspaces.map(id=>esc(workspaces.find(w=>w.id===id)?.title || '工作面已不可用')).join('、') || '—'}</td>
        <td class="small muted" data-l="最近">${esc(dateLabel(row.checked_at))}</td>
        <td data-l="状态"><span class="pill2 ${row.status==='ok'?'run':row.status==='unreachable'||row.status==='auth_required'?'f-open':''}">${status(row.status)}</span></td>
      </tr>`).join('') || '<tr><td colspan="6" class="small muted">此范围暂无连接器</td></tr>'}</tbody></table></div>`;
  }

  function endpoint() {
    if (local) return srow('设备','仅限本人的在线设备',`<select class="field" name="device" aria-label="设备" required disabled>
      <option value="">正在读取设备…</option></select>`)+
      srow('服务名','设备端已登记的 MCP 名称，不能填写命令或路径',`<input class="field" name="reference" aria-label="服务名" maxlength="64" required>`);
    return srow('HTTPS 地址','填写服务器地址和路径',`<input class="field" name="url" aria-label="HTTPS 地址" type="url" maxlength="3072" required>`)+
      srow('认证','',`<select class="field" name="auth" aria-label="认证"><option value="none">无认证</option><option value="bearer">Bearer</option></select>`)+
      srow('Bearer 令牌','由 Mantle 向此地址认证',`<input class="field" name="secret" aria-label="Bearer 令牌" type="password"
        autocomplete="new-password" maxlength="8192" disabled>`);
  }

  async function loadDevices(form) {
    const field=form.elements.device, found=new Map(), visited=new Set();
    const current=()=>active() && adding && local && root.contains(field);
    try {
      let cursor=null;
      do {
        const page=await API.get('/v1/devices?limit=100'+(cursor?'&cursor='+cursor:''));
        if (!current()) return;
        if (!Array.isArray(page?.items) || page.items.length>100) throw Error();
        for (const d of page.items) {
          if (!isId(d?.id) || d.status!=='online' || d.revoked_at!==null || 'shared_by' in d) continue;
          found.set(d.id,typeof d.name==='string' && d.name ? d.name : d.id.slice(-8));
        }
        cursor=page.next_cursor;
        if (cursor!==null && (!isId(cursor) || visited.has(cursor) || !page.items.length)) throw Error();
        visited.add(cursor);
      } while (cursor);
      devices.clear();
      field.innerHTML=option('',found.size?'选择设备':'暂无本人在线设备','',esc);
      for (const [id,name] of found) {
        devices.set(id,name);
        field.insertAdjacentHTML('beforeend',option(id,name+' · '+id.slice(-6),'',esc));
      }
      if (pendingLocal && found.has(pendingLocal.device_id)) field.value=pendingLocal.device_id;
      field.disabled=!found.size;
      form.querySelector('[data-discover]').disabled=field.disabled;
    } catch {
      if (current()) field.innerHTML=option('','设备读取失败，请重新选择接入方式','',esc);
    }
  }

  function renderAdd() {
    return `<form data-connector-form="add" autocomplete="off">${sgroup('添加连接器',
      srow('名称','',`<input class="field" name="name" aria-label="名称" maxlength="40" required>`)+
      srow('接入方式','',`<select class="field" name="transport" aria-label="接入方式">
        <option value="http">远程 HTTPS</option><option value="device_stdio" ${local?'selected':''}>设备 stdio</option></select>`)+
      '<div data-endpoint>'+endpoint()+'</div>'+
      srow('工作面','',workspaceOptions(workspaceId?[workspaceId]:[]))+
      srow('','',`${button('取消','close')} <button data-discover class="btn sm2 primary" ${busy||local?'disabled':''}>添加并发现工具</button>`))}</form>`;
  }

  function renderTool(tool,index) {
    const saved=Object.hasOwn(detail.tool_policy,tool.name)?detail.tool_policy[tool.name]:{};
    const proposed=Object.hasOwn(detail.suggestions,tool.name)?detail.suggestions[tool.name]:{};
    const configured=saved?.action_class;
    const selected=configured || proposed?.action_class || '';
    const actionOptions=actions.some(([value])=>value===selected)?actions:[...actions,[selected,selected]];
    const disabled=busy || detail.status!=='ok' || !changes || unacknowledged().length>0;
    return srow(esc(tool.name),esc(tool.description),`<form data-connector-form="tool" data-index="${index}">
      <label class="small"><input name="enabled" type="checkbox" ${saved?.enabled?'checked':''} ${disabled?'disabled':''}> 启用</label>
      <select class="field" name="action" aria-label="动作类别" ${disabled?'disabled':''}>
        ${actionOptions.map(([value,label])=>option(value,label,selected,esc)).join('')}</select>
      <select class="field" name="decision" aria-label="决定" ${disabled?'disabled':''}>
        ${decisions.map(([value,label])=>option(value,label,(configured?saved?.decision:proposed?.decision)||'',esc)).join('')}</select>
      <button class="btn sm2" ${disabled?'disabled':''}>确认策略</button></form>`);
  }

  function renderDetails() {
    const pending=unacknowledged();
    const changeSummary=pending.map(change=>[ ['新增',change.added],['移除',change.removed],['参数变化',change.changed] ]
      .filter(([,names])=>names.length).map(([label,names])=>label+'：'+names.join('、')).join(' · '));
    const pendingBlock=changes===null?sgroup('工具变更',srow('','',button('重新读取目录变更','retry-changes'))):pending.length?
      sgroup('工具变更',srow('待确认',changeSummary.map(esc).join('<br>'),
        button('确认目录变更','acknowledge','',detail.status==='ok'?'':'disabled'))):'';
    const remove=confirmDelete?button('确认删除','remove','danger')+' '+button('取消删除','cancel-delete'):button('删除','ask-delete','danger');
    return sgroup(esc(detail.name),
      (detail.transport==='device_stdio' ?
      srow('设备 stdio',esc((devices.get(detail.device_id)||'设备')+' · '+detail.device_id.slice(-6)),
        `<span class="small" style="overflow-wrap:anywhere">${esc(detail.command_ref)}</span>`) :
      srow('HTTPS 地址','',`<span class="small" style="overflow-wrap:anywhere;min-width:0">${esc(detail.url)}</span>`)+
      srow('认证',detail.auth_kind==='bearer'?'Bearer · 已配置':'无认证',
        `<details><summary class="small">${detail.auth_kind==='bearer'?'更换令牌':'配置令牌'}</summary>
          <form data-connector-form="credential" autocomplete="off">
            <p class="small muted">更新后所有工具停用，请刷新目录并重新确认策略。</p>
            <input class="field" type="password" name="secret" aria-label="新 Bearer 令牌"
              autocomplete="new-password" maxlength="8192" required>
            <button class="btn sm2" ${busy?'disabled':''}>保存新令牌</button>
          </form></details>`))+
      srow('检查','',`${button('刷新工具目录','refresh')} ${button('测试连通性','test')}`)+
      srow('范围','',`<form data-connector-form="workspaces">${workspaceOptions(detail.workspaces)}
        <button class="btn sm2" ${busy?'disabled':''}>保存工作面</button></form>`)+
      srow('管理','',`${remove} ${button('关闭详情','close')}`))
      +pendingBlock+sgroup('工具策略',detail.tools.map(renderTool).join('') || srow('暂无工具','',''));
  }

  function paint() {
    if (!active()) return;
    const header=mgH('连接器（MCP）',support,
      rows?button(ic('plus',14)+'添加连接器','add','primary',ws!=='all'&&!workspaceId?'disabled':''):'');
    root.innerHTML=header+
      (error?rows?`<p class="small" role="alert">${esc(error)}</p>`:`<div class="mgerr" role="alert"><p>${esc(error)}</p>${busy?'':button('重试','reload')}</div>`:'')+
      (notice?`<p class="small muted" role="status">${esc(notice)}</p>`:'')+
      (busy?'<p class="small muted" role="status">正在处理…</p>':'')+
      (!rows && !busy && !error?button('重试','reload'):'')+
      renderList()+(adding?renderAdd():detail?renderDetails():'');
    if (adding && local && !busy) {
      const form=root.querySelector('[data-connector-form="add"]');
      if (pendingLocal) {
        form.elements.name.value=pendingLocal.name;
        form.elements.reference.value=pendingLocal.command_ref;
        for (const box of form.querySelectorAll('[name="workspace"]')) {
          box.checked=pendingLocal.workspaces.includes(box.value);
        }
      }
      void loadDevices(form);
    }
  }

  function load(force=true) {
    return cache.swr('list',()=>API.get(base),(response,{stale})=>{
      if (!Array.isArray(response?.items)) throw Error();
      rows=response.items.map(item=>parseConnector(item));
      if (stale) paint();
    },{force,root,active});
  }

  function replace(value,id) {
    const row=parseConnector(value,id);
    rows=rows.some(item=>item.id===row.id)?rows.map(item=>item.id===row.id?row:item):[...rows,row];
    return row;
  }

  async function loadChanges() {
    if (detail.transport==='device_stdio' && !devices.has(detail.device_id)) {
      const id=detail.device_id;
      const current=await API.get('/v1/devices/'+id).catch(()=>null);
      if (!active()) return;
      if (current?.id===id && typeof current.name==='string' && current.revoked_at===null &&
          !('shared_by' in current)) devices.set(id,current.name);
    }
    const items=await API.get(path(detail.id)+'/changes');
    if (!Array.isArray(items) || !items.every(item=>item.connector_id===detail.id &&
        typeof item.acknowledged==='boolean' && ['added','removed','changed'].every(key=>
          Array.isArray(item[key]) && item[key].every(name=>typeof name==='string')))) throw Error();
    changes=items;
  }

  async function run(operation) {
    if (!active() || busy) return;
    busy=true;
    error=notice='';
    paint();
    try {
      await operation();
    } catch (failure) {
      if (!active()) return;
      if (failure?.status===409 && (detail || !adding)) {
        detail=null;
        changes=null;
        await load().catch(()=>{rows=null});
        error='连接器已更新，请重新打开后再试。';
      } else if (failure?.status===404) {
        detail=null;
        changes=null;
        await load().catch(()=>{rows=null});
        error='连接器、工作面或设备已不可用。';
      } else if (failure?.status===409) error='连接器名称已存在。';
      else if (failure?.status===422) error='无法保存，请检查地址、认证或工具策略。';
      else if (failure?.status===502) error=(adding && local) || detail?.transport==='device_stdio' ?
        '无法发现工具，请检查设备连接和已登记的服务名。' : '无法发现工具，请检查连接器地址。';
      else error='连接器操作失败，请重试。';
    } finally {
      busy=false;
      paint();
    }
  }

  root.addEventListener('change',event=>{
    const select=event.target;
    if (!active() || busy) return;
    if (select.matches('form[data-connector-form="add"] select[name="transport"]')) {
      const form=select.form;
      if (form.elements.secret) form.elements.secret.value='';
      pendingLocal=null;
      local=select.value==='device_stdio';
      form.querySelector('[data-endpoint]').innerHTML=endpoint();
      form.querySelector('[data-discover]').disabled=local;
      if (local) void loadDevices(form);
      return;
    }
    if (!select.matches('form[data-connector-form="add"] select[name="auth"]')) return;
    const field=select.form.elements.secret;
    field.disabled=select.value!=='bearer';
    field.required=!field.disabled;
    if (field.disabled) field.value='';
  });
  root.addEventListener('submit',event=>{
    const form=event.target;
    event.preventDefault();
    if (!active() || busy) return;
    const kind=form.dataset.connectorForm;
    if (kind==='add') {
      const {name,url,auth,secret,device,reference}=form.elements;
      const body={name:name.value.trim(),workspaces:workspacesFrom(form)};
      if (local) {
        if (!device || device.disabled || !devices.has(device.value)) return;
        if (!isRef(reference.value.trim())) {
          reference.setCustomValidity('服务名以字母或数字开头，仅可包含英文字母、数字、点、下划线和连字符。');
          reference.reportValidity();
          reference.addEventListener('input',()=>reference.setCustomValidity(''),{once:true});
          return;
        }
        Object.assign(body,{transport:'device_stdio',device_id:device.value,command_ref:reference.value.trim()});
        pendingLocal=body;
      } else {
        Object.assign(body,{url:url.value.trim(),auth_kind:auth.value});
        const token=secret.value;
        secret.value='';
        try {
          const address=new URL(body.url);
          if (address.protocol!=='https:' || address.username || address.password || /[?#]/.test(body.url)) throw Error();
        } catch {
          error='请填写 HTTPS 地址，移除其中的账号、查询参数或片段。';
          paint();
          return;
        }
        if (auth.value==='bearer') body.secret=token;
      }
      void run(async()=>{
        try {
          const created=await API.post(base,body);
          if (!active()) return;
          const row=replace(created);
          pendingLocal=null;
          adding=false;
          if (ws==='all'||row.workspaces.includes(workspaceId)) {
            detail=row;
            await loadChanges();
          }
          notice='连接器已添加。';
        } finally {
          delete body.secret;
        }
      });
    }
    if (!detail) return;
    const current=detail, version=current.version;
    if (kind==='credential' && current.transport==='http') {
      const field=form.elements.secret;
      const body={version,auth_kind:'bearer',secret:field.value};
      field.value='';
      void run(async()=>{
        try {
          const updated=await API.patch(path(current.id),body);
          if (!active()) return;
          detail=replace(updated,current.id);
          notice='令牌已更新。请刷新工具目录，再确认策略。';
        } finally {
          delete body.secret;
        }
      });
    } else if (kind==='workspaces') {
      const workspaces=workspacesFrom(form);
      void run(async()=>{
        const updated=await API.patch(path(current.id),{version,workspaces});
        if (!active()) return;
        const row=replace(updated,current.id);
        detail=ws==='all'||row.workspaces.includes(workspaceId)?row:null;
        notice='工作面分配已保存。';
      });
    } else if (kind==='tool' && current.status==='ok' && changes && !unacknowledged().length) {
      const tool=current.tools[Number(form.dataset.index)];
      if (!tool) return;
      const {enabled,action,decision}=form.elements;
      if (!action.value && (enabled.checked || decision.value)) {
        error='请为工具选择动作类别。';
        paint();
        return;
      }
      const review={name:tool.name,input_schema_hash:tool.input_schema_hash,
        policy:{enabled:enabled.checked,action_class:action.value||null,decision:decision.value||null}};
      void run(async()=>{
        const updated=await API.patch(path(current.id),{version,tool_reviews:[review],acknowledge_changes:true});
        if (!active()) return;
        detail=replace(updated,current.id);
        notice='工具策略已确认。';
      });
    }
  });

  root.addEventListener('click',event=>{
    const target=event.target.closest('[data-connector-action]');
    if (!target || !active() || busy) return;
    const action=target.dataset.connectorAction;
    if (['add','close','ask-delete','cancel-delete'].includes(action)) {
      error=notice='';
      if (action==='add'||action==='close') {
        local=false;
        pendingLocal=null;
        adding=action==='add';
        detail=changes=null;
      }
      confirmDelete=action==='ask-delete';
      paint();
      if (adding) root.querySelector('input[name="name"]')?.focus();
      return;
    }
    if (action==='reload') return void run(()=>load());
    if (action==='open' && isId(target.dataset.id)) {
      const id=target.dataset.id;
      if (!rows.some(row=>row.id===id && (ws==='all'||row.workspaces.includes(workspaceId)))) return;
      adding=confirmDelete=false;
      detail=changes=null;
      return void run(async()=>{
        const current=await API.get(path(id));
        if (!active()) return;
        const row=replace(current,id);
        if (ws!=='all' && !row.workspaces.includes(workspaceId)) {
          error='此连接器已移出当前工作面。';
          return;
        }
        detail=row;
        await loadChanges();
      });
    }
    if (!detail) return;
    const {id,version}=detail, url=path(id);
    if (action==='retry-changes') {
      void run(loadChanges);
    } else if (action==='refresh') {
      changes=null;
      void run(async()=>{
        const updated=await API.post(url+'/refresh',{version});
        if (!active()) return;
        detail=replace(updated,id);
        await loadChanges();
        notice='目录检查结果：'+status(detail.status)+'。';
      });
    } else if (action==='test') {
      void run(async()=>{
        const result=await API.post(url+'/test',{version});
        notice='连通性测试：'+status(result.status)+
          (result.status==='ok'&&Number.isSafeInteger(result.tool_count)?' · '+result.tool_count+' 个工具':'')+'。';
      });
    } else if (action==='acknowledge' && detail.status==='ok' && unacknowledged().length) {
      void run(async()=>{
        const updated=await API.patch(url,{version,acknowledge_changes:true});
        if (!active()) return;
        detail=replace(updated,id);
        await loadChanges();
        notice='目录变更已确认。';
      });
    } else if (action==='remove' && confirmDelete) {
      void run(async()=>{
        await API.req('DELETE',url+'?version='+version);
        if (!active()) return;
        rows=rows.filter(item=>item.id!==id);
        detail=changes=null;
        confirmDelete=false;
        notice='连接器已删除。';
      });
    }
  });
  void run(()=>load(false));
}
