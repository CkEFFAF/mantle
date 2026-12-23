// Studio never calls a provider directly. These are the gateway's built-in defaults.
export const providers = {
  deepseek: ['DeepSeek','DS','accent','https://api.deepseek.com'],
  opencode_go: ['OpenCode Go','OC','gray','https://opencode.ai/inference/go/openai/v1'],
  openai: ['OpenAI','AI','teal','https://api.openai.com/v1'],
  anthropic: ['Anthropic','A','amber','https://api.anthropic.com'],
  openai_compat: ['OpenAI 兼容','+','gray',''],
  cloudflare: ['Cloudflare · 语义搜索','CF','amber',''],
};
export const statusText = {unchecked:'未测试', ok:'已接入', invalid:'密钥无效', unreachable:'连接失败'};
export const uuid = value => typeof value === 'string' && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(value);
const revision = n => Number.isSafeInteger(n) && n > 0;
export const accountValid = a => uuid(a?.id) && ['user','instance'].includes(a.kind) &&
  Object.hasOwn(providers,a.adapter) && typeof a.label === 'string' && revision(a.version) &&
  (a.base_url === null || typeof a.base_url === 'string') && Object.hasOwn(statusText,a.status);
export const modelValid = m => uuid(m?.account_id) && typeof m.enabled === 'boolean' &&
  typeof m.model === 'string' && /^[a-zA-Z0-9_.:/@-]{1,128}$/.test(m.model) &&
  !m.model.split('/').some(part => !part || part === '.' || part === '..');

function failure(status, verify=false) {
  return Object.assign(new Error('Model settings request failed'), {status,verify});
}
export function problem(err) {
  return ({
    401:'登录状态已变化，请重新登录。', 403:'当前会话没有操作权限，请重新打开设置。',
    404:'此账号或模型已不可用。', 409:'设置已被修改，请关闭抽屉并重新读取后核对。',
    422:'配置未通过校验，请核对名称、地址及密钥格式。', 429:'请求过于频繁，请稍后再试。',
    503:'服务暂时不可用，请稍后再试。',
  })[err?.status] || '无法确认操作结果，请刷新核对。';
}

export function modelClient({live, owner, active}) {
  const check = () => {
    if (!active() || !owner || live.uid !== owner) throw failure(401);
  };
  async function request(path, options={}) {
    check();
    const reply = await fetch(path, {
      mode:'same-origin', credentials:'same-origin', redirect:'error', cache:'no-store', ...options,
    }).catch(() => { throw Object.assign(Error('network'), {offline:true}) });
    check();
    if (!reply.ok) {
      const code = reply.status === 401 && (await reply.json().catch(()=>null))?.error?.code;
      throw Object.assign(failure(reply.status, code === 'step_up_required'), {
        rejectedProof: path === '/v1/auth/step-up' && reply.status === 401,
      });
    }
    const result = reply.status === 204 ? null : await reply.json();
    check();
    return result;
  }
  async function session() {
    const user = await request('/v1/auth/session');
    if (user?.user_id !== owner || user.mfa_pending || typeof user.csrf_token !== 'string' || !user.csrf_token)
      throw failure(401);
    check();
    live.csrf = user.csrf_token;
    return live.csrf;
  }
  async function write(method, path, data, key) {
    const csrf = await session();
    const headers = {'X-CSRF-Token':csrf, 'Content-Type':'application/json'};
    if (key) headers['Idempotency-Key'] = key;
    return request(path, {method, headers, body:JSON.stringify(data)});
  }
  async function verify(proof) {
    await write('POST','/v1/auth/step-up',proof);
    if (live.uid === owner) live.csrf = null;
  }
  return {get:request, write, session, verify};
}

// Do not display credentials embedded in a URL. The editor only configures HTTPS
// cloud accounts. The device process owns its loopback URL and model identity.
export function cloudUrl(raw) {
  if (typeof raw !== 'string' || !/^https:\/\//i.test(raw) || /[?#@\\\s]/.test(raw)) return '';
  try {
    const url = new URL(raw);
    if (url.username || url.password || !url.hostname || url.href.length > 2083) return '';
    const host = url.hostname.replace(/\.$/,'');
    if (host === 'localhost' || host.endsWith('.localhost') || host.startsWith('127.') ||
        ['0.0.0.0','[::]','[::1]'].includes(host)) return '';
    return url.href.replace(/\/+$/, '');
  } catch { return '' }
}
// Cloudflare is asked for by account ID. The gateway accepts no other address for it.
const workersAi = /^https:\/\/api\.cloudflare\.com\/client\/v4\/accounts\/([0-9a-f]{32})\/ai\/v1$/;
export const accountId = url => workersAi.exec(url || '')?.[1] || '';
export function accountEdit(a, label, url, secret, note=a.note || '') {
  const existing = !!a.id;
  if (existing && (a.kind !== 'user' || !accountValid(a))) return {error:'仅可配置自己的供应商。'};
  label = label.trim();
  if (!label || [...label].length > 80) return {error:'请填写 1 至 80 个字符的名称。'};
  const credential = secret.trim();
  let next = url.trim();
  if (a.adapter === 'cloudflare') {
    if (!/^[0-9a-f]{32}$/i.test(next)) return {error:'Account ID 是 32 位的字母和数字，请从 Workers AI 页面复制。'};
    next = 'https://api.cloudflare.com/client/v4/accounts/' + next.toLowerCase() + '/ai/v1';
  }
  const endpoint = cloudUrl(next || providers[a.adapter][3]);
  if (!endpoint) return {error:'请填写不含凭据、查询参数或片段的 HTTPS 地址。'};
  const changing = existing && endpoint !== cloudUrl(a.base_url || providers[a.adapter][3]);
  if (changing && !credential) return {error:a.adapter === 'cloudflare' ? '更换 Account ID 时请重新输入 API 令牌。' : '更换服务地址时请重新输入 API Key，原密钥不会发往新地址。'};
  if ((!existing || credential) && ([...credential].length < 8 || [...credential].length > 512))
    return {error:'API Key 需要 8 至 512 个字符。'};
  const body = existing ? {version:a.version} : {adapter:a.adapter};
  if (label !== a.label || !existing) body.label = label;
  if (changing || (!existing && next)) body.base_url = endpoint;
  if (credential) body.credential = credential;
  if (note.trim() !== (a.note || '')) body.note = note.trim();
  return {body:existing && Object.keys(body).length === 1 ? null : body};
}

export function monthlyLimits(limits, id) {
  if (!uuid(id) || !Array.isArray(limits)) return [];
  return limits.filter(l => l?.period === 'month' && ['usd','cny'].includes(l.unit) &&
    l.target?.account === id && Object.keys(l.target).length === 1 && uuid(l.id) && revision(l.version));
}
export function limitEdit(limit, value) {
  if (!limit || value === limit.amount) return {};
  if (!/^\d{1,12}(\.\d{1,6})?$/.test(value) || Number(value) <= 0)
    return {error:'月度上限必须大于零，最多保留六位小数。'};
  const {label,target,period,unit,action,switch_profile,version} = limit;
  return {body:{label,target,period,unit,action,switch_profile,version,amount:value}};
}

// The page edits a main model and one backup. A longer or conditional route stays
// read-only here, because saving it would silently discard fallbacks or restrictions.
export function simpleRoute(profile) {
  if (!profile) return true;
  if (!revision(profile.version) || ![1,2].includes(profile.bindings?.length)) return false;
  return profile.bindings.every(b => Object.entries(b.conditions || {}).every(([key,value]) => {
    if (['capabilities','projects'].includes(key)) return Array.isArray(value) && !value.length;
    if (key === 'avoid_peak') return value === false;
    return ['max_cost_per_call','min_quota_headroom'].includes(key) && value === null;
  }));
}
