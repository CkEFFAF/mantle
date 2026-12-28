// Run offline: node --test clients/studio/test/research-board-query.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

// Assemble the same board module as the Studio build. Charts show the axis on hover.
const src = name => readFileSync(new URL('../src/' + name + '.js', import.meta.url), 'utf8');
const code = src('board-view').replace('/*@CHARTS@*/', () => src('board-charts'))
  .replace('/*@EDITOR@*/', () => src('board-editor'))
  .replace('/*@LAB@*/', () => src('research-lab')).replace('/*@WHY@*/', () => src('research-why'))
  .replace('export function mountBoards', 'function mountBoards');
function setup() {
  const events = {}, tip = { style: {}, offsetWidth: 150, offsetHeight: 50 };
  const page = {
    document: {
      addEventListener(name, fn) { events[name] = fn },
      querySelector: () => null, createElement: () => tip, body: { append() {} },
    },
    addEventListener() {}, setInterval() {}, localStorage: { getItem: () => 'board' }, ResizeObserver: class {}, innerWidth: 1200, innerHeight: 800, queueMicrotask,
  };
  runInNewContext(code, page);
  let state;
  const board = page.mountBoards({
    esc: v => String(v).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
    ic: () => '', S: {}, number: String, state: () => state, baselines: () => [], baselineId: () => null,
  });
  return {
    queryWidget(result, fields = {}) {
      const def = { type: 'query', view: result.view, ...fields };
      const current = { id: 'test', name: 'Test', definition: { widgets: [def] } };
      state = { current, boards: [current], widgets: [result] };
      return board.panel(state, false);
    },
    hover(html) {
      const svg = {
        dataset: { plot: html.match(/data-plot="([^"]+)"/)[1] },
        querySelector: () => ({}), getBoundingClientRect: () => ({ left: 0, top: 0, width: 720, height: 240 }),
      };
      events.pointermove({ target: { closest: () => svg }, clientX: 0, clientY: 0 });
      assert.equal(tip.hidden, false);
      return tip.innerHTML;
    },
  };
}

test('frames render as tables with grades and aggregates', () => {
  const page = setup();
  const html = page.queryWidget({ kind: 'frame', view: 'table', columns: ['acc'], rows: [
    { label: 'v1', runs: 1, values: { acc: 0.6 }, grades: {} },
    { label: 'v2<x>', runs: 2, values: { acc: 0.72, 'acc:std': 0.02, 'acc:delta': 0.12, 'acc:level': 3 },
      grades: { acc: { code: 'up3', label: '高' } } },
  ] }, { title: '对比' });
  assert.match(html, /<b title="对比">对比<\/b>/);
  assert.match(html, /v2&lt;x&gt; <span class="muted">2 次/);
  assert.match(html, /class="gd up3" title="高">\+0\.12<\/span>/);
  assert.match(html, /<th class="r" title="acc">acc<\/th>/);
  assert.match(html, /0\.72<span class="muted"> ±0\.02<\/span>/);
  assert.doesNotMatch(html, /acc:level/);
});

test('series, heatmaps, scatter and tiles', () => {
  const page = setup();
  const line = page.queryWidget({ kind: 'series', axis: 'epoch', encode: { smooth: 0.5 },
    series: [{ label: 'v1', metric: 'loss', points: [[1, 1], [2, 0.5]] }] }, { view: 'line' });
  assert.match(line, /<polyline/);
  assert.match(line, /aria-label="loss"/);
  assert.match(page.hover(line), /<b>epoch 1<\/b>.*v1<em class="num">1<\/em>/);
  const heat = page.queryWidget({ kind: 'results', items: [{ label: 'v1', at: { epoch: 3 }, kind: 'array',
    payload: { axes: [{ labels: ['a', 'b'] }, { labels: ['a', 'b'] }], values: [[0.8, 0.2], [-0.1, 0.9]] },
    top: [{ labels: ['a', 'b'], value: 0.2 }] }] }, { result: 'val/confusion' });
  assert.match(heat, /v1 epoch 3<\/div>/);
  assert.match(heat, /title="a → b：0\.2">0\.2<\/td>/);
  assert.match(heat, /<li>a → b <span class="num muted">0\.2<\/span><\/li>/);
  const scatter = page.queryWidget({ kind: 'frame', view: 'scatter', columns: ['params', 'acc'],
    rows: [{ label: 'v1', values: { params: 10, acc: 0.6 } }, { label: 'v2', values: { params: 20, acc: 0.7 } }] });
  assert.equal((scatter.match(/<circle/g) || []).length, 2);
  const tile = page.queryWidget({ kind: 'frame', view: 'tile', columns: ['acc'], rows: [{ label: 'v2', values: { acc: 0.7 } }] });
  assert.match(tile, /class="bdstat"><span class="small muted">v2<\/span><b class="num">0\.7<\/b>/);
});
