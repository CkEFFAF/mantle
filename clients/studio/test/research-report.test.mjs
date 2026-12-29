// Run offline: node --test clients/studio/test/research-report.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const code = readFileSync(new URL('../src/research-report.js', import.meta.url), 'utf8')
  .replace("import('/studio/weekly-report.js?v=__WEEKLY_TAG__')", 'Promise.resolve({ mountWeekly })');
const first = 'user:alice/domain:research/project:vision';
const second = 'user:alice/domain:research/project:speech';
const report = (markdown, scope_id = first, id = 'w1', state = 'done') => ({ id, scope_id, markdown, state, parts: {}, stats: {}, metrics: [] });
const row = (id = 'w1') => ({ id, period_start: '2026-01-13T09:00:00Z', period_end: '2026-01-20T09:00:00Z' });
const settle = () => new Promise(resolve => setImmediate(resolve));

function setup() {
  // Replacing innerHTML discards old controls, just like a Studio render.
  const calls = [], copied = [], notices = [], groups = [];
  const draft = { value: '', dispatchEvent(event) { this.event = event.type }, focus() { this.focused = true } };
  const request = (method, path, body) => new Promise((resolve, reject) => calls.push({ method, path, body, resolve, reject }));
  const host = {
    set innerHTML(html) {
      this.html = html;
      this.nodes = new Map([...html.matchAll(/<(?:select|button)\b[^>]*\b(data-report-[a-z]+)([^>]*)>/g)]
        .map(([, attr, tail]) => ['[' + attr + ']', { disabled: tail.includes('disabled') }]));
    },
    querySelector: key => host.nodes?.get(key) || null,
    querySelectorAll: () => [],
  };
  const page = {
    scope: first, calls, copied, notices, host, URLSearchParams, Event, draft, groups,
    S: { ws: 'research' }, sideGo: (...args) => groups.push(args), liveResearchOpenVariant() {},
    liveResearchScope: () => page.scope, mountWeekly: () => ({ page: r => '<main>' + page.esc(r.markdown) + '</main>' }),
    API: { get: path => request('GET', path), post: (path, body) => request('POST', path, body) },
    document: { getElementById: id => id === 'ask' ? draft : null, querySelectorAll: selector => selector === '[data-live-report]' ? [host] : [] },
    navigator: { clipboard: { writeText: async text => copied.push(text) } },
    esc: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
    uiState: (kind, text, { action = '' }) => '<div class="ust ust-' + kind + '">' + page.esc(text) + action + '</div>',
    ic: () => '', toast: message => notices.push(message),
    button: name => host.querySelector('[data-report-' + name + ']'),
    render: () => { host.innerHTML = page.liveReportPanel(); page.liveReportBind() },
    async answer(...values) { for (const v of values) { await settle(); calls.at(-1).resolve(v); await settle() } },
  };
  runInNewContext(code, page);
  return page;
}

test('no project makes no requests; a project reads its list and then the latest issue once', async () => {
  const page = setup();
  page.scope = '';
  page.render();
  assert.equal(page.calls.length, 0);
  assert.match(page.host.html, /先选择科研项目/);
  assert.equal(page.button('generate'), null);
  for (const name of ['copy', 'refresh', 'send']) assert.equal(page.button(name).disabled, true);
  page.scope = first;
  page.render(); page.render();
  const load = page.liveReportLoad(first);
  await settle();
  assert.deepEqual(page.calls.map(c => c.method + ' ' + c.path), ['GET /v1/research/weekly?scope=' + encodeURIComponent(first)]);
  await page.answer([row('w2'), row('w1')], report('这一期 <img>', first, 'w2'));
  await load;
  assert.equal(page.calls[1].path, '/v1/research/weekly/w2');
  assert.match(page.host.html, /这一期 &lt;img&gt;/);
  assert.match(page.host.html, /value="w2" selected/);
});

test('ask the bots once, then copy and send the original Markdown', async () => {
  const page = setup();
  page.render();
  await page.answer([]);
  assert.match(page.host.html, /还没有周报/);
  assert.equal(page.button('copy').disabled, true);
  const generate = page.button('generate').onclick, done = generate();
  await generate();
  await settle();
  assert.equal(page.calls.length, 2);
  assert.equal(page.calls[1].method + ' ' + page.calls[1].path, 'POST /v1/research/weekly/write');
  assert.deepEqual({ ...page.calls[1].body }, { scope: first });
  await page.answer({ ...report('# 周报', first, 'w1', 'writing'), started: true }, [row()]);
  await done;
  assert.equal(page.button('generate').disabled, true);
  await page.button('copy').onclick();
  assert.deepEqual(page.copied, ['# 周报']);
  page.button('send').onclick();
  assert.deepEqual(page.groups, [['research', 'g']]);
  assert.deepEqual([page.draft.value, page.draft.event, page.draft.focused], ['# 周报', 'input', true]);
  assert.equal(page.calls.length, 3);
  page.navigator.clipboard.writeText = async () => { throw new Error('do not echo') };
  await page.button('copy').onclick();
  assert.match(page.notices.at(-1), /复制失败/);
  assert.doesNotMatch(page.notices.join(), /do not echo/);
});

test('an old response never lands in another project, nor in a new visit to the same one', async () => {
  const page = setup();
  void page.liveReportLoad(first);
  await settle();
  page.scope = second;
  page.liveReportReset();
  const next = page.liveReportLoad(second);
  await page.answer([row()], report('项目二', second));
  await next;
  const { onclick: oldCopy } = page.button('copy'), { onclick: oldSend } = page.button('send');
  page.scope = first;
  assert.doesNotMatch(page.liveReportPanel(), /项目二/);
  page.liveReportReset();
  await oldCopy(); oldSend();
  assert.deepEqual([page.groups, page.copied, page.draft.value], [[], [], '']);
  const back = page.liveReportLoad(first);
  await page.answer([row()], report('当前项目一'));
  await back;
  const count = page.calls.length;
  page.calls[0].resolve([row('old')]);
  await settle();
  assert.equal(page.calls.length, count);
  assert.match(page.host.html, /当前项目一/);
});

test('failed and foreign reads stay private, and a failed start is never repeated by itself', async () => {
  const page = setup();
  const load = page.liveReportLoad(first);
  await settle();
  page.calls[0].reject(new Error('private query'));
  await load;
  assert.match(page.host.html, /读取失败/);
  assert.equal(page.button('generate'), null);
  for (const answers of [[null], [{}], [[row()], report('private', second)], [[row()], { id: 'w1', scope_id: first }]]) {
    const refresh = page.button('refresh').onclick();
    await page.answer(...answers);
    await refresh;
    assert.match(page.host.html, /读取失败/);
    assert.doesNotMatch(page.host.html, /private/);
  }
  const retry = page.button('refresh').onclick();
  await page.answer([]);
  await retry;
  const start = page.button('generate').onclick();
  await settle();
  page.calls.at(-1).reject(new Error('private mutation'));
  await start;
  page.render();
  assert.match(page.host.html, /没有确认开始/);
  assert.equal(page.calls.filter(call => call.method === 'POST').length, 1);
  assert.doesNotMatch(page.host.html, /private/);
});
