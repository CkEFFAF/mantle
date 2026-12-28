// Run offline: node --test clients/studio/test/research-record-code.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const load = (...names) => {
  const page = {
    document: { addEventListener() {}, querySelectorAll: () => [], querySelector: () => null },
    esc: v => String(v).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
    ic: () => '', boardNumber: n => String(n), boardColor: () => '#000', boardCurve: () => '',
    S: { fs: null }, PN: {}, WeakMap, Map, Set, Number, String, Object, Array, Math, JSON,
  };
  page.globalThis = page;
  for (const name of names) runInNewContext(readFileSync(new URL('../src/' + name, import.meta.url), 'utf8'), page);
  return page;
};

test('grades get one style per size and direction, unknown codes fall back to flat', () => {
  const page = load('research-record.js');
  const table = {
    spec: { rows: [{ kind: 'variant', id: 'v' }] },
    cells: [{ row: 0, metric: 'acc', value: 0.8 }, { row: 0, metric: 'loss', value: 0.2 }],
    deltas: { v: {
      acc: { parent: { delta: 0.05, level: 4, code: 'up4', label: '非常高' } },
      loss: { parent: { delta: -0.01, level: -2, code: 'down2', label: '较低' },
        baselines: { 'B-01': { delta: 0, level: 0, code: '<x>', label: '持平' } } },
    } },
  };
  const html = page.recordMetrics(table, 'v');
  assert.match(html, /class="gd up4"[^>]*><i aria-hidden="true">↑↑↑<\/i>父变体 · 非常高 \+0\.05/);
  assert.match(html, /class="gd down2"[^>]*><i aria-hidden="true">↓↓<\/i>父变体 · 较低 -0\.01/);
  assert.match(html, /class="gd flat"[^>]*><i aria-hidden="true">→<\/i>B-01 · 持平/);
  assert.doesNotMatch(html, /<x>/);
  for (const c of ['up4', 'up1', 'flat', 'down1', 'down4']) assert.match(html, new RegExp(`gdlegend.*gd ${c}`));
});

test('analysis verdict is shown with its tone', () => {
  const page = load('research-why.js', 'research-record.js');
  const html = page.recordDetail({ figures: [] }, { id: 'v', notes: { rationale: '来自 F-03 的分析' },
    analysis: { verdict: '部分符合预期', lines: ['acc 非常高'] } });
  assert.match(html, /<dt>依据<\/dt><dd>来自 F-03 的分析<\/dd>/);
  assert.match(html, /rst warn">部分符合预期/);
});

test('codebase card shows data and architecture, escapes text, links only shared excerpts', () => {
  const page = load('research-code.js');
  const card = {
    id: 'r1', name: 'core', commit: 'abcdef1234567', version: 2, summary: '<b>ResNet</b>',
    excerpts: [{ id: 'models/net.py:EdgeNet', path: 'models/net.py' }],
    card: {
      frameworks: ['PyTorch'],
      datasets: [{ name: 'TailSet', path: 'data/tail.py', init_args: ['root'], excerpt: 'data/tail.py:TailSet' }],
      models: [{ name: 'EdgeNet', path: 'models/net.py', submodules: [['encoder', 'Block(dim)<script>']],
        forward_args: ['x'], excerpt: 'models/net.py:EdgeNet' }],
      entry: [{ path: 'train.py', kind: 'train', flags: ['--config'] }],
      warnings: [{ key: 'api_key' }],
    },
  };
  const html = page.codeCardHtml(card);
  assert.match(html, /TailSet/);
  assert.match(html, /<td class="mk">encoder<\/td><td><code>Block\(dim\)&lt;script&gt;<\/code>/);
  assert.match(html, /forward\(x\)/);
  assert.match(html, /&lt;b&gt;ResNet&lt;\/b&gt;/);
  assert.match(html, /data-code-excerpt="models\/net.py:EdgeNet"/);
  assert.doesNotMatch(html, /data-code-excerpt="data\/tail.py:TailSet"/);
  assert.match(html, /训练/);
  assert.match(html, /1 处配置字段疑似密钥/);
  assert.match(page.codeCardsHtml({ cards: [] }), /codebase scan --repo/);
  assert.equal(page.codeCardsHtml({ busy: true, cards: [] }), '');
});

test('only a card for the requested repository can use its identity or labels', async () => {
  const page = load('research-code.js');
  const responses = [
    {repo_id:'foreign',card:{models:[{name:'Foreign model'}]}},
    {repo_id:'r2',id:'foreign',name:'Foreign repository',summary:'Approved summary',
      card:{models:[null,{name:'Approved model'}]},
      excerpts:[null,{id:'live',path:'model.py'},{id:'./unexpected',path:'model.py'}]},
  ];
  const paths = [];
  page.API = {get: async path => { paths.push(path); return responses.shift(); }};
  const cards = await page.codeCards(new Map([['r1','First repository'],['r2','Second repository']]),()=>true);
  assert.deepEqual(paths,['/v1/research/repos/r1/card','/v1/research/repos/r2/card']);
  assert.equal(cards.length,1);
  assert.equal(cards[0].id,'r2');
  assert.equal(cards[0].excerpts.length,1);
  assert.match(page.codeCardsHtml({cards}), /Second repository.*Approved model/s);
  assert.doesNotMatch(page.codeCardsHtml({cards}), /Foreign/);
});

test('leaving the project stops the other card requests', async () => {
  const page = load('research-code.js');
  const paths = [];
  let current = true;
  page.API = {get: async path => { paths.push(path); current = false; return {repo_id:'r1',card:{}}; }};
  await page.codeCards(new Map([['r1','First repository'],['r2','Second repository']]),()=>current);
  assert.deepEqual(paths,['/v1/research/repos/r1/card']);
});
