// Only project verified data into the current panel's navigation. Never cache across scopes.
function settingsBadge(root,section,count,label) {
  const item=root.closest('#mgmt')?.querySelector('.mgnav [data-s="'+section+'"]');
  if (!item) return;
  item.querySelector(':scope > em')?.remove();
  if (!Number.isSafeInteger(count) || count<=0) return;
  const badge=document.createElement('em');
  if (section==='channels') badge.className='bad';
  badge.textContent=String(count);
  badge.title=label;
  item.appendChild(badge);
}

// The session cookie can change in another tab without remounting Studio.
// Check identity after receiving data and before every mutation, including step-up retries.
function settingsSession(API,uid,active,invalidate) {
  async function verify() {
    if (!active()) throw Error();
    const s=await API.get('/v1/auth/session');
    if (!active()) throw Error();
    if (!s || s.user_id!==uid || s.mfa_pending || !s.csrf_token) {
      invalidate();
      throw Error();
    }
  }
  return {
    verify,
    async read(paths,optional=[]) {
      const responses=await Promise.all([
        ...paths.map(path=>API.get(path)),
        ...optional.map(path=>API.get(path).catch(()=>null)),
      ]);
      await verify();
      return responses;
    },
    async get(path) {
      const response=await API.get(path);
      await verify();
      return response;
    },
    async write(method,path,body,current) {
      await verify();
      if (!current()) throw Error();
      const response=await API.req(method,path,body);
      await verify();
      return response;
    },
  };
}
