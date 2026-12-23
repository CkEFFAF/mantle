// Run offline: node --test clients/studio/test/research-board-query.test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const page = {
  document: { addEventListener() {}, querySelectorAll: () => [], querySelector: () => null },
  esc: v => String(v).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  ic: () => '', S: {}, setInterval() {}, Math, Number, String, Object, Array, JSON, Set, Map,
};
page.globalThis = page;
for (const f of ['research-board.js', 'research-board-edit.js'])
  runInNewContext(readFileSync(new URL('../src/' + f, import.meta.url), 'utf8'), page);

test('frames render as tables with grades and aggregates', () => {
  const html = page.queryWidget({ kind: 'frame', view: 'table', columns: ['acc'], rows: [
    { label: 'v1', runs: 1, values: { acc: 0.6 }, grades: {} },
    { label: 'v2<x>', runs: 2, values: { acc: 0.72, 'acc:std': 0.02, 'acc:delta': 0.12, 'acc:level': 3 },
      grades: { acc: { code: 'up3', label: '高' } } },
  ] }, { title: '对比' });
  assert.match(html, /<b>对比<\/b>/);
  assert.match(html, /v2&lt;x&gt; <span class="small muted">n=2/);
  assert.match(html, /class="gd up3"[^>]*><i>↑↑↑<\/i>高/);
  assert.match(html, /acc · std/);
  assert.doesNotMatch(html, /acc:level/);
});

test('series, heatmaps, scatter and tiles', () => {
  const line = page.queryWidget({ kind: 'series', axis: 'epoch', encode: { smooth: 0.5 },
    series: [{ label: 'v1', metric: 'loss', points: [[1, 1], [2, 0.5]] }] });
  assert.match(line, /<polyline/);
  assert.match(line, />epoch</);
  const heat = page.queryWidget({ kind: 'results', items: [{ label: 'v1', at: { epoch: 3 }, kind: 'array',
    payload: { axes: [{ labels: ['a', 'b'] }, { labels: ['a', 'b'] }], values: [[0.8, 0.2], [-0.1, 0.9]] },
    top: [{ labels: ['a', 'b'], value: 0.2 }] }] }, { result: 'val/confusion' });
  assert.match(heat, /epoch=3/);
  assert.match(heat, /title="a → b: 0.2"/);
  assert.match(heat, /<li>a → b · 0.2<\/li>/);
  const scatter = page.queryWidget({ kind: 'frame', view: 'scatter', columns: ['params', 'acc'],
    rows: [{ label: 'v1', values: { params: 10, acc: 0.6 } }, { label: 'v2', values: { params: 20, acc: 0.7 } }] });
  assert.equal((scatter.match(/<circle/g) || []).length, 2);
  const tile = page.queryWidget({ kind: 'frame', view: 'tile', columns: ['acc'], rows: [{ label: 'v2', values: { acc: 0.7 } }] });
  assert.match(tile, /class="tile"/);
});
