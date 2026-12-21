// Keep the one-use command inside the open settings section. Nothing goes into
// application state, URLs, telemetry, or storage. A new owner needs a new form.
const requestOptions = {
  credentials: 'same-origin', mode: 'same-origin', redirect: 'error', cache: 'no-store',
};
const expired = () => Object.assign(new Error('Session changed'), { status: 401 });

async function session(owner, active) {
  if (!active()) throw expired();
  const response = await fetch('/v1/auth/session', requestOptions);
  if (!response.ok) throw expired();
  const data = await response.json();
  if (!active() || data.user_id !== owner || data.mfa_pending || !data.csrf_token) throw expired();
  return data.csrf_token;
}

async function post(path, body, csrf, key) {
  const headers = { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf };
  if (key) headers['Idempotency-Key'] = key;
  const response = await fetch(path, { ...requestOptions, method: 'POST', headers, body: JSON.stringify(body) });
  if (!response.ok) {
    const failure = await response.json().catch(() => null);
    throw Object.assign(new Error('Request failed'), {
      status: response.status, verify: response.status === 401 && failure?.error?.code === 'step_up_required',
    });
  }
  return response;
}

export async function issuePairing({ owner, live, active, hints, key, proof }) {
  let csrf = await session(owner, active);
  if (proof) {
    const verified = await post('/v1/auth/step-up', proof, csrf);
    if (verified.status !== 204) throw expired();
    if (live.uid === owner) live.csrf = null;
    csrf = await session(owner, active);
  }
  if (!active() || live.uid !== owner) throw expired();
  live.csrf = csrf;
  const reply = await post('/v1/devices/enrollment-tokens', hints, csrf, key);
  const issued = await reply.json();
  await session(owner, active);
  if (!active() || live.uid !== owner) throw expired();
  return issued;
}

export function bindPairing(root, { owner, live, active, refresh }) {
  const open = root.querySelector('[data-pair-open]');
  const host = root.querySelector('[data-pair-host]');
  if (!open || !host) return;
  let closing = null;
  open.disabled = false;
  open.onclick = () => {
    if (closing) return closing();
    host.hidden = false;
    open.setAttribute('aria-expanded', 'true');
    host.innerHTML = `<form method="post" class="sgbox" data-pair-form>
      <div class="srow">
        <div class="sl"><b>配对新设备</b><small class="muted">生成一次性命令，在目标设备上运行。</small></div>
        <button type="button" class="btn sm2" data-pair-close>取消</button>
      </div>
      <div class="srow" data-hints>
        <label class="sl">设备名称<input class="field" name="deviceName" maxlength="100" autocomplete="off" placeholder="选填"></label>
        <label class="sl">标签<input class="field" name="labels" maxlength="512" autocomplete="off" placeholder="用逗号分隔，选填"></label>
        <label class="sl">有效期（分钟）<input class="field" name="ttl" type="number" value="15" min="15" max="1440" required></label>
      </div>
      <div class="srow" data-verify hidden>
        <label class="sl"><span>账号密码</span><input class="field" name="credential" type="password" autocomplete="current-password" disabled></label>
        <button class="link small" type="button" data-factor>使用验证码或恢复码</button>
      </div>
      <div class="srow"><span class="small muted" role="status" aria-live="polite"></span>
        <button type="submit" class="btn primary sm2">生成配对命令</button></div>
    </form>`;
    const form = host.querySelector('form');
    const field = name => form.elements.namedItem(name);
    const verify = form.querySelector('[data-verify]');
    const credential = field('credential');
    const factor = form.querySelector('[data-factor]');
    const status = form.querySelector('[role=status]');
    const submit = form.querySelector('[type=submit]');
    const close = form.querySelector('[data-pair-close]');
    const inputs = [...form.querySelectorAll('[data-hints] input')];
    let code = false, busy = false, issued = false, key, signature, timer;
    const current = () => active() && host.isConnected && host.contains(form) && live.uid === owner;
    function dismiss(notify = true) {
      clearTimeout(timer);
      credential.value = '';
      host.replaceChildren();
      host.hidden = true;
      open.setAttribute('aria-expanded', 'false');
      closing = null;
      if (notify && active()) {
        if (issued) refresh();
        else open.focus();
      }
    }
    closing = dismiss;
    close.onclick = dismiss;
    form.onkeydown = event => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      dismiss();
    };
    factor.onclick = () => {
      code = !code;
      credential.value = '';
      credential.autocomplete = code ? 'one-time-code' : 'current-password';
      credential.previousElementSibling.textContent = code ? '验证码或恢复码' : '账号密码';
      factor.textContent = code ? '使用账号密码' : '使用验证码或恢复码';
      credential.focus();
    };
    function showCommand(result) {
      const until = Date.parse(result.expires_at);
      const commands = result.commands;
      status.textContent = '配对命令已失效，请关闭后重新生成。';
      if (!Number.isFinite(until) || until <= Date.now() ||
          !/^mtl_enroll_[A-Za-z0-9_-]{43}$/.test(result.token) ||
          !commands?.linux || !commands?.windows) return;
      issued = true;
      form.replaceChildren();
      form.innerHTML = `<div class="srow"><div class="sl"><b>仅在目标设备上执行</b><small class="muted">命令含一次性凭据，请勿分享。关闭后无法再查看。</small></div><select class="field" aria-label="目标系统"><option value="linux">Linux / macOS</option><option value="windows">Windows</option></select></div>
        <div class="srow" data-command><code></code><button type="button" class="btn sm2" data-copy>复制命令</button></div>
        <div class="srow"><span class="small muted" role="status"></span><button type="button" class="btn primary sm2" data-done>完成并刷新</button></div>`;
      const system = form.querySelector('select'), command = form.querySelector('code');
      const note = form.querySelector('[role=status]');
      const copy = form.querySelector('[data-copy]');
      const display = () => {
        const value = commands[system.value];
        const host = location.origin;
        const server = system.value === 'windows' ? "'" + host + "'" : host;
        const valid = value === 'mantle device enroll --server ' + server + ' --token ' + result.token;
        if (!valid || !current() || until <= Date.now()) {
          command.textContent = '命令不可用，请重新配对。';
          copy.disabled = true;
          return;
        }
        command.textContent = value;
        copy.disabled = false;
        note.textContent = new Date(until).toLocaleTimeString('zh-CN') + ' 前有效';
      };
      system.onchange = display;
      display();
      copy.onclick = async () => {
        if (!current() || until <= Date.now()) return;
        try {
          await navigator.clipboard.writeText(command.textContent);
          note.textContent = '已复制，请只在目标设备上运行。';
        } catch {
          note.textContent = '浏览器未允许复制，请手动选择命令。';
        }
      };
      form.querySelector('[data-done]').onclick = dismiss;
      timer = setTimeout(dismiss, Math.min(until - Date.now(), 86400000));
      system.focus();
    }
    form.onsubmit = async event => {
      event.preventDefault();
      if (busy || issued || !current()) return;
      const labels = field('labels').value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
      if (labels.length > 32 || labels.some(label => label.length > 64)) {
        status.textContent = '最多 32 个标签，每个不超过 64 个字符。';
        return;
      }
      const hints = { name: field('deviceName').value.trim() || null, labels, projects: [], ttl_minutes: field('ttl').valueAsNumber };
      if (JSON.stringify(hints) !== signature) {
        signature = JSON.stringify(hints);
        key = crypto.randomUUID();
      }
      const proof = verify.hidden ? null : code ? { code: credential.value.trim() } : { password: credential.value };
      credential.value = '';
      busy = true;
      status.textContent = proof ? '正在验证…' : '正在生成…';
      for (const input of [...inputs, credential, factor, submit]) input.disabled = true;
      try {
        const result = await issuePairing({ owner, live, active: current, hints, key, proof });
        if (current()) showCommand(result);
      } catch (error) {
        if (!current()) return;
        if (error.verify) {
          verify.hidden = false;
          credential.required = true;
          submit.textContent = '确认并生成';
          status.textContent = '请先确认身份，本次配对将自动继续。';
        } else if (error.status === 429) status.textContent = '操作过于频繁，请稍后再试。';
        else if (error.status === 401 || error.status === 403) {
          status.textContent = proof ? '验证未通过，请检查凭据或重新登录。' : '登录状态已变更，请刷新页面。';
        } else status.textContent = '配对未完成，请稍后重试。';
      } finally {
        busy = false;
        if (!issued && current()) {
          for (const input of [...inputs, factor, submit]) input.disabled = false;
          credential.disabled = verify.hidden;
          if (!verify.hidden) credential.focus();
        }
      }
    };
    field('deviceName').focus();
  };
  return () => closing?.(false);
}
