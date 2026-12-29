// 周报的一页（0027）：图、数字、窄屏、深色，恶意文字只当文字显示。
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { entries, issue, scope } from '../test/weekly-fixture.mjs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const read = p => readFileSync(new URL(p, import.meta.url), 'utf8'), shots = process.env.SHOTS
const loader = read('../src/research-report.js').replace("import('/studio/weekly-report.js?v=__WEEKLY_TAG__')", () => 'Promise.resolve({ mountWeekly })')
const setup = `
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
  const ic = () => '', S = { ws:'research' }, sideGo = () => {}, uiState = (k, t, o = {}) => '<div>' + esc(t) + (o.action || '') + '</div>';
  const f = window.f = { said: [], opened: [], calls: [], copied: [] }, toast = t => f.said.push(t);
  const liveResearchScope = () => ${JSON.stringify(scope)}, liveResearchOpenVariant = id => f.opened.push(id);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText: async t => { f.copied.push(t) } } });
  const API = {
    async get(p) { f.calls.push(p); return structuredClone(p.includes('?') ? f.entries : f.issues[p.split('/').pop()]) },
    async post(p, b) { f.calls.push([p, b]); return structuredClone(f.made) },
  };
`
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1180, height: 1000 }, timezoneId: 'Asia/Shanghai' }), errors = []
  page.on('pageerror', e => errors.push(e.message)); page.setDefaultTimeout(4000)
  // In the real panel box, with the styles other modules add to the page: a class name they share broke the layout once.
  const others = /const CSS = `([\s\S]*?)`/.exec(read('../src/chat-activity.js'))[1]
  assert.match(others, /\.wk[>{]/)
  await page.setContent(`<style>${read('../src/app.css')}</style><div class="gbody" id="host" style="position:fixed;inset:0;overflow:auto"></div><style>${others}</style>`)
  await page.addScriptTag({ content: read('../src/weekly-report.js').replace('export function', 'function') + setup + loader })
  await page.evaluate(([entries, now, old]) => {
    Object.assign(f, { entries, issues: { w2: now, w1: old } })
    document.getElementById('host').innerHTML = liveReportPanel(); liveReportBind()
  }, [entries, issue(), issue({ id: 'w1', parts: { ...issue().parts, summary: { headline: '上一期 <img src=x onerror=alert(1)>', points: [{ text: '旧的' }], next: [{ text: '旧计划', why: '' }] } } })])
  const root = page.locator('[data-live-report]')
  await root.getByRole('heading', { name: /物体识别是当前上限/ }).waitFor()
  const said = await root.innerText()
  for (const words of [/跑完 34 个实验/, /为什么做/, /怎么设计/, /说明什么/, /71\.20 \+10\.00\s*SOTA/, /39\.40 −1\.10/, /基线没有这项/, /F-44/, /还缺：/, /下周先做/, /另外 2 个实验没有写/]) assert.match(said, words)
  // 从上到下一栏：每一节都在上一节下面，和页面一样宽。
  const column = () => root.locator('.wkpage').evaluate(el => { const r = [...el.children].map(c => c.getBoundingClientRect()), w = el.getBoundingClientRect().width; return r.length > 4 && r.every((x, i) => Math.abs(x.width - w) < 2 && (!i || x.top >= r[i - 1].bottom)) })
  assert.ok(await column())
  // 图：框不重叠，线不穿过不相干的框，字都在框里。
  const drawn = await root.locator('.wkfig').first().evaluate(el => {
    const boxes = [...el.querySelectorAll('g')].map(g => ({ r: g.querySelector('rect').getBBox(), t: [...g.querySelectorAll('text')].map(t => t.getBBox()) }))
    const hit = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height
    const overlap = boxes.some((a, i) => boxes.some((b, j) => i < j && hit(a.r, b.r)))
    const inside = boxes.every(b => b.t.every(t => t.x >= b.r.x && t.x + t.width <= b.r.x + b.r.width && t.y >= b.r.y - 1 && t.y + t.height <= b.r.y + b.r.height + 1))
    const crossed = [...el.querySelectorAll('path:not(.tip)')].filter(p => { const n = p.getTotalLength(); for (let i = 0; i <= 60; i++) { const q = p.getPointAtLength(n * i / 60); if (boxes.some(b => q.x > b.r.x + 2 && q.x < b.r.x + b.r.width - 2 && q.y > b.r.y + 2 && q.y < b.r.y + b.r.height - 2)) return true } return false }).length
    return { n: boxes.length, fresh: el.querySelectorAll('g.new').length, overlap, inside, crossed }
  })
  assert.deepEqual(drawn, { n: 7, fresh: 1, overlap: false, inside: true, crossed: 0 })
  const look = async name => { if (shots) { await page.locator('#host').evaluate(e => { e.style.cssText = 'position:relative' }); await page.screenshot({ path: `${shots}/weekly-${name}.png`, fullPage: true }); await page.locator('#host').evaluate(e => { e.style.cssText = 'position:fixed;inset:0;overflow:auto' }) } }
  await look('light')
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark' }); await look('dark')
  await page.evaluate(() => { delete document.documentElement.dataset.theme })
  await page.setViewportSize({ width: 390, height: 900 })
  assert.ok(await column()); assert.ok(await page.locator('#host').evaluate(e => e.scrollWidth <= e.clientWidth)); await look('phone')
  await page.setViewportSize({ width: 1180, height: 1000 })
  await root.getByRole('button', { name: 'obj-encoder/locenc-s2020' }).click()
  assert.deepEqual(await page.evaluate(() => f.opened), ['v1'])
  await root.getByText('LaTeX 源码').click(); await root.getByRole('button', { name: '复制 LaTeX' }).click()
  assert.match(await page.evaluate(() => f.copied.at(-1)), /begin\{table\}/)
  // 换一期；里面的 HTML 只是文字。
  await root.locator('[data-report-issue]').selectOption('w1')
  await root.getByRole('heading', { name: /上一期 <img/ }).waitFor()
  assert.equal(await root.locator('img').count(), 0)
  // 现在汇总：交给 Bot，先显示服务器整理的。
  const p = issue().parts
  await page.evaluate(made => { f.made = made }, { ...issue({ state: 'writing', parts: { experiments: { auto: true, items: p.experiments.items }, findings: { auto: true, items: p.findings.items } } }), started: true })
  await root.getByRole('button', { name: '现在汇总' }).click()
  await root.getByRole('status').waitFor()
  assert.match(await root.getByRole('status').innerText(), /Bot 正在写，实验、发现、总结还没交/)
  assert.ok(await root.getByRole('button', { name: '现在汇总' }).isDisabled())
  assert.deepEqual(await page.evaluate(() => f.calls.filter(Array.isArray)), [['/v1/research/weekly/write', { scope }]])
  assert.deepEqual(errors, [])
  console.log('PASS weekly report: figures, numbers, issues, phone width')
} finally { await browser.close() }
