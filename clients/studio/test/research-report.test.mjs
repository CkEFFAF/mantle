// Run offline: node --test clients/studio/test/research-report.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const code = readFileSync(new URL('../src/research-report.js', import.meta.url), 'utf8');
const first = 'user:alice/domain:research/project:vision';
const second = 'user:alice/domain:research/project:speech';
const report = (body, scope_id = first) => ({
  scope_id, body, template_version: 2,
  period_start: '2026-01-11T16:00:00Z', period_end: '2026-01-18T16:00:00Z',
});

function setup() {
  // Replacing innerHTML discards old controls, just like a Studio render.
  const calls = [], copied = [], notices = [], groups = [];
  const draft = {
    value: '', dispatchEvent(event) { this.event = event.type }, focus() { this.focused = true },
  };
  function request(method, path, body) {
    return new Promise((resolve, reject) => calls.push({ method, path, body, resolve, reject }));
  }
  const host = {
    set innerHTML(html) {
      this.html = html;
      this.nodes = new Map([...html.matchAll(/<(?:select|button)\b[^>]*\b(data-report-[a-z]+)([^>]*)>/g)]
        .map(([, attr, tail]) => ['[' + attr + ']', { disabled: tail.includes('disabled') }]));
    },
    querySelector: key => host.nodes?.get(key) || null,
  };
  const page = {
    scope: first, calls, copied, notices, host, URLSearchParams, Event, draft, groups,
    S: { ws: 'research' }, sideGo: (...args) => groups.push(args),
    liveResearchScope: () => page.scope,
    API: { get: path => request('GET', path), post: (path, body) => request('POST', path, body) },
    document: { getElementById: id => id === 'ask' ? draft : null, querySelectorAll: selector => selector === '[data-live-report]' ? [host] : [] },
    navigator: { clipboard: { writeText: async text => copied.push(text) } },
    esc: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
    uiState: (kind, text, { action = '' }) => '<div class="ust ust-' + kind + '">' + page.esc(text) + action + '</div>',
    ic: () => '', toast: message => notices.push(message),
    button: name => host.querySelector('[data-report-' + name + ']'),
    period: value => page.button('period').onchange({ target: { value } }),
    render: () => { host.innerHTML = page.liveReportPanel(); page.liveReportBind() },
  };
  runInNewContext(code, page);
  return page;
}

test('no project makes no requests; a mounted project fetches its selected week', async () => {
  const page = setup();
  page.scope = '';
  page.render();
  assert.equal(page.calls.length, 0);
  assert.match(page.host.html, /先选择科研项目/);
  assert.equal(page.button('generate'), null);
  for (const name of ['copy', 'refresh', 'send', 'period']) assert.equal(page.button(name).disabled, true);
  page.scope = first;
  page.render();
  page.render();
  const initialLoad = page.liveReportLoad(page.scope);
  assert.equal(page.calls.length, 1);
  assert.equal(page.calls[0].method, 'GET');
  assert.equal(page.calls[0].path, '/v1/research/reports?scope=' + encodeURIComponent(first) + '&period=this');
  page.calls[0].resolve([]);
  await initialLoad;
  assert.match(page.host.html, /本周尚未生成周报/);
  assert.equal(page.button('generate').disabled, false);
  assert.equal(page.button('copy').disabled, true);
  assert.match(page.host.html, /disabled>发到群聊/);
  assert.doesNotMatch(page.host.html, /3DSSG|edge-pool|r-0438/);
});

test('generate explicitly for last week, render safe sections, copy original Markdown', async () => {
  const page = setup();
  page.render();
  const previous = page.period('last');
  assert.match(page.calls[1].path, /period=last$/);
  page.calls[1].resolve([]);
  await previous;
  assert.match(page.host.html, /上周尚未生成周报/);
  const generate = page.button('generate').onclick;
  const done = generate();
  await generate();
  assert.equal(page.calls.length, 3);
  const call = page.calls[2];
  assert.equal(call.method, 'POST');
  assert.equal(call.path, '/v1/research/reports/generate');
  assert.deepEqual({ ...call.body }, { scope: first, period: 'last' });
  const body = '# 实验周报\n\n## 正在运行\n- A\\_B &lt;img src=x&gt;\n- <script>unsafe</script>\n\n## 下周计划\n1. V2\n';
  call.resolve(report(body));
  await done;
  page.calls[0].resolve([report('迟到的本周报告')]);
  await new Promise(resolve => setImmediate(resolve));
  page.render();
  assert.match(page.host.html, /value="last" selected/);
  assert.match(page.host.html, /<h3>正在运行<\/h3><ul><li>A_B &lt;img src=x&gt;/);
  assert.match(page.host.html, /<ol><li>V2<\/li><\/ol>/);
  assert.doesNotMatch(page.host.html, /<script>|<img|迟到的本周报告/);
  await page.button('copy').onclick();
  assert.deepEqual(page.copied, [body]);
  assert.equal(page.button('generate').disabled, false);
  assert.match(page.host.html, /data-report-generate>重新生成/);
  assert.equal(page.button('send').disabled, false);
  page.button('send').onclick();
  assert.deepEqual(page.groups, [['research', 'g']]);
  assert.equal(page.draft.value, body);
  assert.equal(page.draft.event, 'input');
  assert.equal(page.draft.focused, true);
  assert.equal(page.calls.length, 3);
  page.navigator.clipboard.writeText = async () => { throw new Error('do not echo') };
  await page.button('copy').onclick();
  assert.match(page.notices.at(-1), /复制失败/);
  assert.doesNotMatch(page.notices.join(), /do not echo/);
});

test('reset invalidates an old response even when returning to the same project', async () => {
  const page = setup();
  const load = page.liveReportLoad(first);
  page.scope = second;
  page.liveReportReset();
  const next = page.liveReportLoad(second);
  page.calls[1].resolve([report('项目二', second)]);
  await next;
  assert.match(page.host.html, /项目二/);
  const oldCopy = page.button('copy').onclick;
  const oldSend = page.button('send').onclick;
  page.scope = first;
  assert.doesNotMatch(page.liveReportPanel(), /项目二/);
  page.liveReportReset();
  await oldCopy();
  oldSend();
  assert.deepEqual(page.groups, []);
  assert.equal(page.draft.value, '');
  assert.deepEqual(page.copied, []);
  const back = page.liveReportLoad(first);
  page.calls[2].resolve([report('当前项目一')]);
  await back;
  page.calls[0].resolve([report('旧版项目一')]);
  await load;
  assert.match(page.host.html, /当前项目一/);
  assert.doesNotMatch(page.host.html, /旧版项目一|项目二/);
});

test('failed and foreign reads stay private, and a failed write is never retried automatically', async () => {
  const page = setup();
  const load = page.liveReportLoad(first);
  page.calls[0].reject(new Error('private query'));
  await load;
  assert.match(page.host.html, /读取失败/);
  assert.doesNotMatch(page.host.html, /private query/);
  assert.equal(page.button('generate'), null);
  assert.equal(page.button('copy').disabled, true);
  assert.equal(page.button('send').disabled, true);
  for (const bad of [null, {}, [report('private', second)], [report('private'), report('private')]]) {
    const refresh = page.button('refresh').onclick();
    page.calls.at(-1).resolve(bad);
    await refresh;
    assert.match(page.host.html, /读取失败/);
    assert.doesNotMatch(page.host.html, /private/);
  }
  const retry = page.button('refresh').onclick();
  page.calls.at(-1).resolve([]);
  await retry;
  const save = page.button('generate').onclick();
  page.calls.at(-1).reject(new Error('private mutation'));
  await save;
  page.render();
  assert.equal(page.button('generate'), null);
  assert.match(page.host.html, /生成未确认/);
  assert.equal(page.calls.filter(call => call.method === 'POST').length, 1);
  assert.doesNotMatch(page.host.html, /private/);
});

test('a late generation never replaces the next project or its copy action', async () => {
  const page = setup();
  const pending = page.liveReportLoad(first);
  page.calls[0].resolve([]);
  await pending;
  const generating = page.button('generate').onclick();
  page.scope = second;
  page.liveReportReset();
  const next = page.liveReportLoad(second);
  page.calls[2].resolve([report('current', second)]);
  await next;
  page.calls[1].resolve(report('previous'));
  await generating;
  assert.doesNotMatch(page.host.html, /previous/);
  await page.button('copy').onclick();
  assert.deepEqual(page.copied, ['current']);
});
