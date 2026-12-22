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

// One signed-in request. A step-up, when the server asks for one, uses the proof typed in the form.
async function signed({ owner, live, active, proof }, run) {
  let csrf = await session(owner, active);
  if (proof) {
    const verified = await post('/v1/auth/step-up', proof, csrf);
    if (verified.status !== 204) throw expired();
    if (live.uid === owner) live.csrf = null;
    csrf = await session(owner, active);
  }
  if (!active() || live.uid !== owner) throw expired();
  live.csrf = csrf;
  const reply = await run(csrf);
  const data = await reply.json();
  await session(owner, active);
  if (!active() || live.uid !== owner) throw expired();
  return data;
}

export const issuePairing = ({ hints, key, relay, ...who }) => signed(who, csrf => relay
  ? post('/v1/devices/' + relay.from_device + '/links/' + relay.id + '/enrollment', {}, csrf)
  : post('/v1/devices/enrollment-tokens', hints, csrf, key));

const ALIAS = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/;
const PORT = 16443;
const STEPS = ['选择中转设备', '在中转设备上授权', '登记内网设备', '允许并连接'];
const clock = at => new Date(at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });

export function bindPairing(root, { owner, live, active, refresh, reread, getRelay, devices = () => [] }) {
  const open = root.querySelector('[data-pair-open]');
  const host = root.querySelector('[data-pair-host]');
  if (!open || !host) return;
  let closing = null, changed = null;
  open.disabled = false;
  open.onclick = () => start(null);
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-pair-relay]');
    if (!button || !active() || closing) return;
    const relay = getRelay(button.dataset.pairRelay);
    if (relay) start(relay);
  });

  function start(relay) {
    if (closing) return closing();
    host.hidden = false;
    open.setAttribute('aria-expanded', 'true');
    host.innerHTML = `<form method="post" class="sgbox pairf" data-pair-form>
      <header><div class="sl"><b>配对新设备</b><small class="muted">先在目标设备上装好 Mantle 设备客户端。</small></div>
        <button type="button" class="btn sm2" data-pair-close>取消</button></header>
      <div class="pairway" role="radiogroup" aria-label="这台设备怎么联网">
        <label><input type="radio" name="way" value="direct"><span><b>能直接上网</b><small>电脑、云服务器，或能访问外网的 GPU 服务器</small></span></label>
        <label><input type="radio" name="way" value="relay"><span><b>只能从内网访问</b><small>经另一台在线设备用 SSH 接入，例如只能从工位登录的服务器</small></span></label>
      </div>
      <div class="pairbody" data-pair-body></div>
      <div class="pairrow" data-verify hidden>
        <label><span>账号密码</span><input class="field" name="credential" type="password" autocomplete="current-password" disabled></label>
        <button class="link small" type="button" data-factor>使用验证码或恢复码</button>
      </div>
      <footer><span class="small" role="status" aria-live="polite"></span><button type="submit" class="btn primary sm2"></button></footer>
    </form>`;
    const form = host.querySelector('form');
    const field = name => form.elements.namedItem(name);
    const body = form.querySelector('[data-pair-body]');
    const ways = [...form.querySelectorAll('[name=way]')];
    const verify = form.querySelector('[data-verify]');
    const credential = field('credential');
    const factor = form.querySelector('[data-factor]');
    const status = form.querySelector('footer [role=status]');
    const submit = form.querySelector('[type=submit]');
    let code = false, busy = false, issued = false, key, signature, timer, poll, step = null;
    const current = () => active() && host.isConnected && host.contains(form) && live.uid === owner;
    const name = id => devices().find(d => d.row.id === id)?.row.name || '中转设备';
    const say = (text, bad) => { status.textContent = text; status.classList.toggle('bad', !!bad) };
    function dismiss(notify = true) {
      clearTimeout(timer);
      clearTimeout(poll);
      credential.value = '';
      host.replaceChildren();
      host.hidden = true;
      open.setAttribute('aria-expanded', 'false');
      closing = changed = null;
      if (notify && active()) {
        if (issued) refresh();
        else open.focus();
      }
    }
    closing = dismiss;
    form.querySelector('[data-pair-close]').onclick = dismiss;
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
    // Commands are written as text and copied from the page, never kept anywhere else.
    body.addEventListener('click', async event => {
      const button = event.target.closest('[data-copy]');
      if (!button || !current()) return;
      try {
        await navigator.clipboard.writeText(button.dataset.copy === 'code' ? step.token : button.parentElement.querySelector('code').textContent);
        if (current()) say('已复制');
      } catch { if (current()) say('浏览器未允许复制，请手动选择。', true) }
    });
    const command = (label, text, mark = '') => {
      const row = document.createElement('div');
      row.className = 'paircmd';
      row.innerHTML = `<span class="small muted"></span><div><code ${mark}></code><button type="button" class="btn sm2" data-copy>复制</button></div>`;
      row.querySelector('span').textContent = label;
      row.querySelector('code').textContent = text;
      return row;
    };
    const wait = text => `<p class="small pairwait" role="status">${text}</p>`;
    // The list tells when the new device is there; ask for it while the page waits.
    const watch = () => {
      clearTimeout(poll);
      poll = setTimeout(() => { if (current()) { reread?.(); watch() } }, 4000);
    };

    async function send(run, working) {
      const proof = verify.hidden ? null : code ? { code: credential.value.trim() } : { password: credential.value };
      credential.value = '';
      busy = true;
      say(proof ? '正在验证…' : working);
      const locked = [...form.querySelectorAll('.pairbody input,.pairbody select'), ...ways, credential, factor, submit].filter(i => !i.disabled);
      for (const input of locked) input.disabled = true;
      try {
        const result = await run({ owner, live, active: current, proof });
        if (!current()) return;
        verify.hidden = true;
        credential.required = false;
        say('');
        return result;
      } catch (error) {
        if (!current()) return;
        if (error.verify) {
          verify.hidden = false;
          credential.required = true;
          submit.textContent = '确认并继续';
          say('请先确认身份，然后自动继续。');
        } else if (error.status === 429) say('操作过于频繁，请稍后再试。', true);
        else if (step && error.say?.[error.status]) say(error.say[error.status], true);
        else if (error.status === 401 || error.status === 403) {
          say(proof ? '验证未通过，请检查凭据或重新登录。' : '登录状态已变更，请刷新页面。', true);
        } else say('没有成功，请稍后重试。', true);
      } finally {
        busy = false;
        if (current()) {
          for (const input of locked) input.disabled = false;
          credential.disabled = verify.hidden;
          if (!verify.hidden) credential.focus();
        }
      }
    }
    const explain = table => error => { error.say = table; throw error };

    /* ---- a device with its own way out ---- */
    const direct = {
      paint() {
        body.innerHTML = `<div class="pairrow">
          <label>设备名称<input class="field" name="deviceName" maxlength="100" autocomplete="off" placeholder="选填，默认用主机名"></label>
          <label>标签<input class="field" name="labels" maxlength="512" autocomplete="off" placeholder="选填，用逗号分隔"></label>
          <label class="short">有效期（分钟）<input class="field" name="ttl" type="number" value="15" min="15" max="1440" required></label></div>`;
        submit.textContent = '生成配对命令';
        submit.hidden = false;
      },
      async submit() {
        const labels = field('labels').value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
        if (labels.length > 32 || labels.some(label => label.length > 64)) return say('最多 32 个标签，每个不超过 64 个字符。', true);
        const hints = { name: field('deviceName').value.trim() || null, labels, projects: [], ttl_minutes: field('ttl').valueAsNumber };
        if (JSON.stringify(hints) !== signature) {
          signature = JSON.stringify(hints);
          key = crypto.randomUUID();
        }
        const result = await send(who => issuePairing({ ...who, hints, key }), '正在生成…');
        if (result) this.show(result);
      },
      show(result) {
        const until = Date.parse(result.expires_at), commands = result.commands;
        say('配对命令已失效，请关闭后重新生成。', true);
        if (!Number.isFinite(until) || until <= Date.now() || !commands?.linux || !commands?.windows ||
            !/^mtl_enroll_[A-Za-z0-9_-]{43}$/.test(result.token)) return;
        issued = true;
        for (const way of ways) way.disabled = true;
        const known = new Set(devices().map(d => d.row.id));
        body.innerHTML = `<div class="pairrow"><div class="sl"><b>在目标设备上运行</b><small class="muted">命令含一次性凭据，请勿分享。关闭后无法再查看。</small></div>
          <select class="field" aria-label="目标系统"><option value="linux">Linux / macOS</option><option value="windows">Windows</option></select></div>`;
        const row = command('', '');
        body.append(row);
        body.insertAdjacentHTML('beforeend', wait('等待设备登记…'));
        const system = body.querySelector('select'), text = row.querySelector('code'), copy = row.querySelector('[data-copy]');
        const display = () => {
          const value = commands[system.value], at = location.origin;
          const server = system.value === 'windows' ? "'" + at + "'" : at;
          const valid = value === 'mantle device enroll --server ' + server + ' --token ' + result.token;
          copy.disabled = !valid || !current() || until <= Date.now();
          text.textContent = copy.disabled ? '命令不可用，请重新配对。' : value;
          say(copy.disabled ? '' : clock(until) + ' 前有效');
        };
        system.onchange = display;
        display();
        finish();
        changed = () => {
          const fresh = devices().find(d => !known.has(d.row.id));
          if (!fresh) return;
          clearTimeout(poll);
          body.querySelector('.pairwait').textContent = `「${fresh.row.name}」已登记。在设备上运行 mantle device run 保持在线。`;
          body.querySelector('.pairwait').classList.add('ok');
        };
        timer = setTimeout(dismiss, Math.min(until - Date.now(), 86400000));
        watch();
        system.focus();
      },
    };
    const finish = (label = '完成并刷新') => {
      submit.hidden = true;
      form.querySelector('[data-done]')?.remove();
      submit.insertAdjacentHTML('afterend', '<button type="button" class="btn primary sm2" data-done></button>');
      form.querySelector('[data-done]').textContent = label;
      form.querySelector('[data-done]').onclick = dismiss;
    };

    /* ---- a device behind another one ---- */
    const behind = {
      at: !relay ? 0 : relay.to_device ? 3 : 1, relay, token: '',
      paint() {
        form.querySelector('[data-done]')?.remove();
        submit.hidden = false;
        body.innerHTML = `<ol class="pairsteps">${STEPS.map((title, i) =>
          `<li class="${i < this.at ? 'ok' : i === this.at ? 'on' : ''}" ${i === this.at ? 'aria-current="step"' : ''}><b>${title}</b><div></div></li>`).join('')}</ol>`;
        const rows = [...body.querySelectorAll('li>div')], here = rows[this.at];
        if (this.relay) rows[0].textContent = name(this.relay.from_device) + ' · SSH 别名 ' + this.relay.alias;
        [this.pick, this.prepare, this.enroll, this.connect][this.at].call(this, here);
      },
      pick(box) {
        const able = devices().filter(d => !d.row.shared_by && d.row.status === 'online' && d.node?.relay);
        if (!able.length) {
          box.innerHTML = '<p class="small muted">没有可以中转的在线设备。先让能访问内网的那台设备（例如工位）配对并保持在线，它需要装有 OpenSSH。</p>';
          submit.hidden = true;
          return;
        }
        box.innerHTML = `<div class="pairrow"><label>经哪台设备访问<select class="field" name="from"></select></label>
          <label>SSH 别名<input class="field" name="alias" maxlength="63" autocomplete="off" spellcheck="false" placeholder="例如 lab-gpu" required></label></div>
          <details class="small"><summary>别名是什么，怎么配</summary><p class="muted">在中转设备的 <code>~/.ssh/config</code> 里给内网设备起的名字。要求免密登录，并且已经连接过一次。</p>
          <pre>Host lab-gpu
  HostName 10.0.0.8
  User me
  IdentityFile ~/.ssh/id_ed25519</pre><p class="muted">检查：在中转设备上运行 <code>ssh 别名 mantle --help</code>，不问密码就能看到帮助，说明登录和客户端都准备好了。</p></details>`;
        field('from').replaceChildren(...able.map(d => new form.ownerDocument.defaultView.Option(d.row.name, d.row.id)));
        submit.textContent = '下一步';
      },
      prepare(box) {
        box.append(command('在「' + name(this.relay.from_device) + '」上运行，15 分钟内有效', 'mantle device relay prepare ' + this.relay.alias + ' --link ' + this.relay.id));
        submit.textContent = '已运行，开启登记';
      },
      enroll(box) {
        const { server, port, until } = this;
        box.append(command('在内网设备上运行', 'mantle device enroll --server ' + server + ' --via ' + this.relay.from_device + ' --via-port ' + port, 'data-via'));
        box.insertAdjacentHTML('beforeend', `<div class="paircmd"><span class="small muted">提示输入时，填这个一次性配对码（${clock(until)} 前有效）</span><div><code data-one-time>••••••••••••</code>
          <button type="button" class="btn sm2" aria-pressed="false" data-reveal>显示</button><button type="button" class="btn sm2" data-copy="code">复制</button></div></div>${wait('等待内网设备登记…')}`);
        const reveal = box.querySelector('[data-reveal]'), value = box.querySelector('[data-one-time]');
        reveal.onclick = () => {
          if (!current() || Date.now() >= until) return dismiss();
          const show = reveal.getAttribute('aria-pressed') !== 'true';
          value.textContent = show ? this.token : '••••••••••••';
          reveal.textContent = show ? '隐藏' : '显示';
          reveal.setAttribute('aria-pressed', String(show));
        };
        finish('关闭');
        timer = setTimeout(dismiss, Math.min(until - Date.now(), 900000));
        watch();
        reveal.focus();
      },
      connect(box) {
        const target = this.relay.to_device;
        box.append(command('在「' + name(this.relay.from_device) + '」上运行，允许它连接这台设备', 'mantle device relay allow ' + this.relay.alias + ' --target ' + target + ' --port ' + PORT));
        box.insertAdjacentHTML('beforeend', `<p class="small muted">${PORT} 是内网设备本机的空闲端口，被占用时换一个 1024 以上的。以后中转设备上线会自动重连。</p>`);
        submit.textContent = '已运行，连接';
      },
      // Moves on by itself once the device behind the relay has enrolled.
      changed() {
        const row = devices().flatMap(d => d.routes || []).find(l => l.id === this.relay?.id);
        if (!row?.to_device) return;
        if (this.at === 2) {
          clearTimeout(timer);
          clearTimeout(poll);
          this.token = '';
          this.relay = row;
          this.at = 3;
          this.paint();
          say('内网设备已登记，还差最后一步。');
        } else if (this.at === 3 && this.opened && row.status === 'online') this.done();
      },
      done() {
        clearTimeout(poll);
        this.at = 4;
        body.querySelectorAll('li').forEach(li => { li.className = 'ok'; li.removeAttribute('aria-current') });
        body.querySelector('li:last-child>div').textContent = name(this.relay.to_device) + ' 经 ' + name(this.relay.from_device) + ' 接入，以后会自动重连。';
        say('「' + name(this.relay.to_device) + '」已连接');
        finish();
      },
      async submit() {
        const base = '/v1/devices/';
        if (this.at === 0) {
          const from = field('from').value, alias = field('alias').value.trim();
          if (!ALIAS.test(alias)) return say('别名只能用字母、数字、点、横线和下划线。', true);
          const link = await send(who => signed(who, csrf => post(base + from + '/links', { alias }, csrf)
            .catch(explain({ 404: '这台设备已不可用，请换一台。', 409: '这台设备上已经用过这个别名，请换一个，或在设备的「概览」里移除旧接入。', 422: '别名只能用字母、数字、点、横线和下划线。' }))), '正在创建…');
          if (!link) return;
          this.relay = { id: link.id, from_device: from, alias: link.alias, to_device: null };
          issued = true;
          this.at = 1;
          this.paint();
          reread?.();
        } else if (this.at === 1) {
          const relay = this.relay;
          const result = await send(who => issuePairing({ ...who, relay }).catch(explain({
            403: '中转设备还没有授权。请先运行上面的命令。', 409: '这条接入已经登记过设备，请刷新。', 503: '连不上内网设备。请检查中转设备在线，并且能免密运行 ssh ' + relay.alias + '。' })), '正在打开登记通道…');
          if (!result) return;
          const until = Date.parse(result.expires_at);
          if (result.server !== location.origin || !Number.isInteger(result.port) || result.port < 1024 || result.port > 65535 ||
              !Number.isFinite(until) || until <= Date.now() || !/^mtl_enroll_[A-Za-z0-9_-]{43}$/.test(result.token)) return say('配对码不可用，请重试。', true);
          issued = true;
          Object.assign(this, { server: result.server, port: result.port, token: result.token, until, at: 2 });
          this.paint();
        } else if (this.at === 3) {
          const result = await send(who => signed(who, csrf => post(base + this.relay.from_device + '/links/' + this.relay.id + '/connect', {}, csrf)
            .catch(explain({ 403: '中转设备还没有允许。请先运行上面的命令。' }))), '正在连接…');
          if (!result) return;
          this.opened = true;
          if (result.status === 'online') return this.done();
          if (result.status === 'pending') { say('通道已打开，等待设备上线…'); watch() }
          else say('通道没有打开。请检查中转设备在线，并且能免密运行 ssh ' + this.relay.alias + ' mantle --help。', true);
        }
      },
    };
    const choose = way => {
      step = way === 'relay' ? behind : direct;
      changed = () => step.changed?.();
      verify.hidden = true;
      credential.required = false;
      credential.disabled = true;
      say('');
      step.paint();
    };
    for (const way of ways) {
      way.checked = way.value === (relay ? 'relay' : 'direct');
      way.onchange = () => { if (!busy && current()) choose(way.value) };
    }
    if (relay) form.querySelector('.pairway').hidden = true;
    form.onsubmit = event => {
      event.preventDefault();
      if (!busy && !submit.hidden && current()) void step.submit();
    };
    choose(relay ? 'relay' : 'direct');
    (relay ? submit : field('deviceName')).focus();
  }
  return Object.assign(() => closing?.(false), { changed: () => changed?.() });
}
