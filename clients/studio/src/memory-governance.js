// Account-level controls keep the frozen settings markup. Only a current panel can publish results.
function mountMemoryRules(panel,{session,active,options}) {
  const path='/v1/memory/settings';
  const here=()=>active() && panel.isConnected;
  const row=(name,description,control)=>`<div class="srow"><div class="sl"><b>${name}</b>
    <small class="muted">${description}</small></div><div class="sc">${control}</div></div>`;
  const section=(title,content)=>`<section class="sgroup"><h3>${title}</h3><div class="sgbox">${content}</div></section>`;
  const toggle=(name,label,on)=>`<label class="switch"><input type="checkbox" name="${name}" aria-label="${label}" ${on?'checked':''}><span></span></label>`;
  const menu=(name,label,list,value)=>`<select name="${name}" class="field" aria-label="${label}">${options(list,String(value??''))}</select>`;
  let version, saving=false, seq=0;
  async function load(message='') {
    const id=++seq;
    panel.textContent='正在读取规则…';
    try {
      const data=await session.get(path);
      if (!here() || seq!==id) return;
      if (!countOK(data.version) || ![null,3,5].includes(data.maintenance_hour) ||
          ![180,365].includes(data.audit_retention_days) || typeof data.automatic_extraction!=='boolean' ||
          typeof data.decay_observations!=='boolean') throw Error();
      version=data.version;
      const extraction=toggle('automatic_extraction','自动提炼',data.automatic_extraction);
      const hour=menu('maintenance_hour','夜间整理',{'3':'03:00','5':'05:00','':'关闭'},data.maintenance_hour);
      const decay=toggle('decay_observations','降级',data.decay_observations);
      const retention=menu('audit_retention_days','保留',{180:'180 天',365:'1 年'},data.audit_retention_days);
      panel.innerHTML=`<form data-memory-policy>
        ${section('写入',row('自动提炼','从你的对话中提炼记忆。',extraction))}
        ${section('生命周期',row('夜间整理','按账号时区执行。关闭后仍会清理已忘记的内容。',hour)+
          row('降级','整理时将 30 天未使用、未确认且没有独立佐证的观察记忆降为暂定。',decay))}
        ${section('审计',row('保留','记忆变更日志的查询范围。访问审计仍为 180 天。',retention))}
        <div class="fgact"><button type="submit" class="btn primary sm2">保存规则</button><span role="status">${message}</span></div></form>`;
    } catch (err) {
      if (here() && id===seq) panel.textContent=err.status===404?'当前实例未提供自动记忆设置。':'规则读取失败，请刷新重试。';
    }
  }
  panel.addEventListener('submit',async event=>{
    event.preventDefault();
    const form=event.target, current=()=>here() && form.isConnected;
    if (saving || !current()) return;
    const f=form.elements;
    const policy={version,automatic_extraction:f.automatic_extraction.checked,decay_observations:f.decay_observations.checked,
      maintenance_hour:f.maintenance_hour.value===''?null:Number(f.maintenance_hour.value),audit_retention_days:Number(f.audit_retention_days.value)};
    saving=true;
    for (const field of f) field.disabled=true;
    try {
      const reply=await session.write('PUT',path,policy,current);
      if (!current()) return;
      if (reply.version!==version+1) throw Error();
      await load('规则已保存。');
    } catch (err) {
      if (current()) await load(err.status===409?'规则已变化，请核对当前设置。':'保存未确认，请核对当前设置。');
    } finally {saving=false}
  });
  load();
  return ()=>{if (!saving) return load()};
}

function questionCards(questions,esc) {
  const title='<h3 class="mg3">冲突询问</h3>';
  if (questions===null) return title+'<p class="small muted">冲突询问暂时不可用。</p>';
  if (!questions.length) return title+'<p class="small muted">暂无待处理的冲突</p>';
  return title+questions.map(q=>{
    const action=(key,label)=>`<button class="btn sm2" data-answer="${key}">${label}</button>`;
    const expire=q.action==='expire';
    return `<div class="qconf open" data-question="${q.id}"><div class="qc2">
      <div><small class="muted">新的</small><b>${expire?'标记为过期':esc(q.proposed_text)}</b></div>
      <span class="arr">⇄</span><div><small class="muted">已有</small><b>${esc(q.existing_text)}</b></div></div>
      <div class="fgact">${action('use_new',expire?'确认过期':'用新的')}${action('keep_old','保留旧的')}
        ${expire?'':action('keep_both','两个都对')}</div></div>`;
  }).join('');
}

function checkedQuestions(rows) {
  if (!Array.isArray(rows) || rows.length>50 || rows.some(q=>!auditUuid(q.id) || !auditUuid(q.existing_memory_id) ||
      !['expire','add','reinforce','update','supersede'].includes(q.action) || typeof q.existing_text!=='string' ||
      (q.action!=='expire' && typeof q.proposed_text!=='string'))) throw Error();
  return rows;
}

const memoryOperations={add:'写入',reinforce:'强化',update:'更新',supersede:'取代',expire:'过期',promote:'升级',
  demote:'降级',archive:'归档',edit:'编辑',forget:'忘记',undo:'撤销',share:'分享',approve:'批准',reject:'拒绝',propose:'提议'};
const memoryDate=value=>new Date(value).toLocaleString('zh-CN',{dateStyle:'short',timeStyle:'short'});

async function showMemoryLineage(panel,{session,uid,esc,active},key,version,onUndo,action=null) {
  const here=()=>active() && panel.isConnected;
  panel.textContent='正在读取谱系…';
  try {
    const item=await session.get('/v1/memory/'+key);
    if (!here()) return;
    if (item.owner_kind!=='user' || item.owner_id!==uid || item.id!==key || !Array.isArray(item.lineage) ||
        !countOK(item.version) || item.lineage.some(l=>!auditUuid(l.id) || !auditTime(l.created_at) ||
          !Object.hasOwn(memoryOperations,l.operation))) throw Error();
    if (version!==item.version && !action) {
      panel.textContent='记忆已更新，请刷新后查看。';
      return;
    }
    const reversible=line=>item.kind!=='knowledge' && !line.undone_by && line.operation!=='undo' &&
      line.memory_id===key && line.after?.version===item.version &&
      (!action || (action.undoable && !action.undone_at && version===item.version && action.action==='memory.'+line.operation));
    // Never show raw actor, provenance, other memories' snapshots or tool arguments.
    const lines=item.lineage.map(line=>`<li><span class="lop">${memoryOperations[line.operation]}</span>
      <span><small class="muted">${memoryDate(line.created_at)}${line.undone_by?' · 已撤销':''}</small>
      ${line.memory_id===key && typeof line.before?.content==='string' && line.before.content!==item.content?
        `<small>原文：${esc(line.before.content)}</small>`:''}</span>
      ${reversible(line)?`<button class="link small" data-undo-line="${line.id}">撤销这一步</button>`:''}</li>`);
    panel.innerHTML=(action?`<h4>当前记忆</h4><p>${esc(item.content)}</p><h4>谱系</h4>`:'')+
      (lines.length?`<ol class="lin">${lines.join('')}</ol>`:'<p class="small muted">暂无可查看的谱系</p>')+
      '<div class="fgact" data-undo-confirm></div><span class="small muted" role="status"></span>';
    const confirm=panel.querySelector('[data-undo-confirm]');
    let chosen=null, busy=false;
    panel.onclick=async event=>{
      const button=event.target.closest('button');
      if (busy || !button || !here()) return;
      if (button.hasAttribute('data-undo-line')) {
        chosen=item.lineage.find(l=>l.id===button.dataset.undoLine && reversible(l));
        confirm.innerHTML='<span>撤销所选变更？</span><button class="btn sm2" data-undo-yes>确认撤销</button><button class="btn sm2" data-undo-cancel>取消</button>';
        return;
      }
      if (button.hasAttribute('data-undo-cancel')) {chosen=null;confirm.replaceChildren();return}
      if (!chosen || !button.hasAttribute('data-undo-yes')) return;
      const current=()=>here() && button.isConnected;
      busy=true;
      try {
        await session.write('POST','/v1/memory/lineage/'+chosen.id+'/undo?target=change',{},current);
        if (current()) await onUndo();
      } catch {
        if (current()) panel.textContent='无法撤销，请刷新并核对最新记录。';
      } finally {busy=false}
    };
  } catch {
    if (here()) panel.textContent='无法读取谱系，请刷新重试。';
  }
}

function mountMemoryMaintenance(panel,ctx) {
  const {session,active,uid}=ctx;
  const here=()=>active() && panel.isConnected;
  let rows=[], next=null, seq=0, undoing=false;
  const open=row=>!row.undone_at && row.undoable;
  // Newest first, one change at a time. A memory edited since then keeps its current text.
  async function undoMany(button,picked) {
    const current=()=>here() && button.isConnected;
    const note=panel.querySelector('[role=status]');
    undoing=true;
    panel.querySelectorAll('button,input').forEach(b=>{b.disabled=true});
    let done=0, kept=0;
    try {
      for (const row of picked) {
        note.textContent='正在撤销 '+(done+kept+1)+' / '+picked.length+'…';
        try {
          const item=await session.get('/v1/memory/'+row.target_id);
          if (!current()) return;
          const line=item.owner_id===uid && item.version===row.after_version && item.lineage?.find(l=>!l.undone_by &&
            l.memory_id===row.target_id && 'memory.'+l.operation===row.action && l.after?.version===item.version);
          if (!line) {kept++;continue}
          await session.write('POST','/v1/memory/lineage/'+line.id+'/undo?target=change',{},current);
          done++;
        } catch(err) {
          if (!current()) return;
          if (![404,409].includes(err.status)) throw err;
          kept++;
        }
      }
      await load(false,`已撤销 ${done} 项。`+(kept?`另外 ${kept} 项之后又有改动，保持现状。`:''));
    } catch {
      if (current()) await load(false,`已撤销 ${done} 项，其余未能确认，请核对下方记录。`);
    } finally {undoing=false}
  }
  async function load(more=false,message='') {
    const id=++seq, query=new URLSearchParams({actor:'writer',limit:60});
    if (more && next) query.set('cursor',next);
    panel.textContent='正在读取维护记录…';
    try {
      const page=await session.get('/v1/actions?'+query);
      if (!here() || id!==seq) return;
      if (!Array.isArray(page.items) || (page.next_cursor!=null &&
          (typeof page.next_cursor!=='string' || page.next_cursor.length>96 || page.next_cursor===query.get('cursor')))) throw Error();
      const changes=page.items.filter(a=>a.actor==='writer' && a.target_owner_id===uid &&
        ['memory.promote','memory.demote','memory.supersede','memory.expire','memory.archive'].includes(a.action) &&
        auditUuid(a.target_id) && auditTime(a.created_at) && countOK(a.after_version));
      rows=more?rows.concat(changes):changes; next=page.next_cursor;
      panel.innerHTML=`<span class="small muted" role="status">${message}</span>
        ${rows.some(open)?`<div class="fgact"><label class="small"><input type="checkbox" data-pick-all> 全选</label>
          <button class="btn sm2" data-undo-many disabled>撤销所选</button></div>`:''}
        <ul class="mlog">${rows.map((row,i)=>`<li>${open(row)?`<input type="checkbox" data-pick="${i}" aria-label="选择这条变更">`:''}<span class="small muted num">${memoryDate(row.created_at)}</span>
          <b>${memoryOperations[row.action.slice(7)]}</b><span class="small" style="flex:1">${row.undone_at?'已撤销':'夜间维护'}</span>
          <button class="link small" data-maintenance="${i}">查看谱系</button></li>`).join('')||'<li>暂无维护记录</li>'}</ul>
        ${next?'<button class="btn sm2" data-maintenance-more>加载更多</button>':''}<div data-history-detail></div>`;
    } catch {
      if (here() && id===seq) panel.textContent='无法读取维护记录，请刷新重试。';
    }
  }
  const picks=()=>[...panel.querySelectorAll('[data-pick]')];
  panel.addEventListener('change',event=>{
    if (event.target.matches('[data-pick-all]')) for (const box of picks()) box.checked=event.target.checked;
    const count=picks().filter(b=>b.checked).length, button=panel.querySelector('[data-undo-many]');
    if (button) {button.disabled=!count;button.textContent=count?`撤销所选 ${count} 项`:'撤销所选'}
  });
  panel.addEventListener('click',event=>{
    const button=event.target.closest('button');
    if (!button || !here() || undoing) return;
    if (button.hasAttribute('data-undo-many')) {
      const picked=picks().filter(b=>b.checked).map(b=>rows[b.dataset.pick]).filter(Boolean);
      if (picked.length) void undoMany(button,picked);
      return;
    }
    if (button.hasAttribute('data-maintenance-more')) return load(true);
    const row=rows[button.dataset.maintenance];
    if (!row) return;
    const detail=panel.querySelector('[data-history-detail]');
    detail.innerHTML='<div class="mdet"></div>';
    showMemoryLineage(detail.firstChild,ctx,row.target_id,row.after_version,()=>load(false,'已撤销。'),row);
  });
  load();
  return ()=>load();
}
