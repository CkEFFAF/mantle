// 设置 › 科研 › 自动化程度（0026）：两档、按轮次叫 Bot、让 Bot 停训练、每晚复核，手机宽度也放得下。
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const read = p => readFileSync(new URL(p, import.meta.url), 'utf8'), shots = process.env.SHOTS
const hub = 'user:me/domain:research/project:hub'
const page0 = `<div id="mgmt" data-s="level"><div class="mgin"><div data-level-page></div></div></div>`
const setup = `
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
  const f = window.f = { writes: [], toasts: [], steps: 0,
    said: { level:'standard', analyst_id:null, reviewer_id:null, review_at:0, zone:null, look_at:[], since:null, weekly_day:1, weekly_at:1020, version:0,
      projects:[{scope_id:'${hub}',analyst_id:'lab',reviewer_id:'cl',reviewed:'2026-12-26',review_outcome:'sent'}] },
    bots: [{id:'lab',name:'实验员 <b>',status:'active',version:3,projects:['${hub}'],tools:['memory.recall','research.queue.submit'],executor:{kind:'native'}},
      {id:'cl',name:'Claude',status:'active',version:1,projects:['${hub}'],tools:[],executor:{kind:'local_agent',agent:'claude'}},
      {id:'far',name:'别处',status:'active',version:1,projects:[],tools:[],executor:{kind:'native'}}] };
  const API = {
    async get(p) {
      if (p === '/v1/research/automation') return structuredClone(f.said);
      if (p === '/v1/bots') return structuredClone(f.bots);
      if (p.startsWith('/v1/bots/')) return structuredClone(f.bots.find(b => p.endsWith(b.id)));
      if (p.startsWith('/v1/scopes?')) return {items:[{id:'${hub}',title:'场景图'}]};
      throw Error(p);
    },
    async req(m, p, body) {
      f.writes.push([m, p, body]);
      if (f.fail) { const status = f.fail; f.fail = 0; throw Object.assign(Error(), {status}) }
      f.said = { ...f.said, ...body, version: body.version + 1 };
      return structuredClone(f.said);
    },
    async patch(p, body) {
      f.writes.push(['PATCH', p, body]);
      if (!f.steps++) throw Object.assign(Error(), {code:'step_up_required'});
      const b = f.bots.find(b => p.endsWith(b.id));
      b.tools = [...b.tools.filter(t => !t.startsWith('research.')), ...body.research_tools]; b.version++;
      return structuredClone(b);
    }
  };
  f.view = mountLevel({ API, esc, toast: t => f.toasts.push(t), stepUp: async () => true });
  f.view.open();
`
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1000, height: 1000 }, timezoneId: 'Asia/Shanghai' }), errors = []
  page.on('pageerror', e => errors.push(e.message)); page.setDefaultTimeout(4000)
  await page.setContent(`<style>${read('../src/app.css')}</style>${page0}`)
  await page.addScriptTag({ content: read('../src/research-level.js').replace('export function', 'function') + setup })
  const root = page.locator('[data-level-page]'), set = key => root.locator(`[data-level-set="${key}"]`)
  const last = () => page.evaluate(() => f.writes.at(-1)), toast = () => page.evaluate(() => f.toasts.at(-1))
  const saved = async n => page.waitForFunction(n => f.writes.length === n && !document.querySelector('[data-level-set=level]').disabled, n)
  await root.getByText('场景图', { exact:true }).waitFor()
  assert.equal(await root.getByRole('radio', { name: /标准/ }).getAttribute('aria-checked'), 'true')
  assert.match(await root.innerText(), /分析：实验员 <b> · 复核：Claude/); assert.match(await root.innerText(), /12-26 已交给 Claude/)
  assert.match(await root.innerText(), /按 Asia\/Shanghai 时间/)
  // 开高度自动化，时区一起存下。
  await root.getByRole('radio', { name: /高度自动化/ }).click(); await saved(1)
  assert.deepEqual(await last(), ['PUT', '/v1/research/automation', { level: 'high', analyst_id: null, reviewer_id: null, review_at: 0, look_at: [], weekly_day: 1, weekly_at: 1020, zone: 'Asia/Shanghai', version: 0 }])
  assert.equal(await root.getByRole('radio', { name: /高度自动化/ }).getAttribute('aria-checked'), 'true')
  // 轮次：中英文逗号都行，去重排好；写错不提交。
  await set('look_at').fill('70，40, 55 40'); await set('look_at').press('Tab'); await saved(2)
  assert.deepEqual((await last())[2].look_at, [40, 55, 70]); assert.equal(await set('look_at').inputValue(), '40, 55, 70')
  await set('look_at').fill('四十'); await set('look_at').press('Tab')
  assert.match(await toast(), /写轮次的数字/); assert.equal(await page.evaluate(() => f.writes.length), 2)
  await set('review_at').fill('23:30'); await set('review_at').press('Tab'); await saved(3)
  assert.equal((await last())[2].review_at, 1410)
  // 只列项目里的 Bot。
  assert.deepEqual(await set('reviewer_id').locator('option').allInnerTexts(), ['自动（Claude）', '实验员 <b>', 'Claude'])
  await set('reviewer_id').selectOption('lab'); await saved(4)
  assert.equal((await last())[2].reviewer_id, 'lab')
  // 停训练是这个 Bot 的权限：别的研究权限原样留着，要再验证一次身份。
  await set('stop').evaluate(e => e.click()); await saved(6)
  assert.deepEqual(await last(), ['PATCH', '/v1/bots/lab', { version: 3, research_tools: ['research.queue.submit', 'research.run.stop'] }])
  assert.equal(await set('stop').isChecked(), true)
  // 别处改过：重新读取，不盖掉。
  await page.evaluate(() => { f.fail = 409; f.said.version = 9; f.said.look_at = [5] })
  await root.getByRole('radio', { name: /标准/ }).click()
  await page.waitForFunction(() => document.querySelector('[data-level-set=look_at]').value === '5')
  assert.match(await toast(), /别处改过/)
  if (shots) await page.screenshot({ path: shots + '/level.png', fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await root.evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  if (shots) await page.screenshot({ path: shots + '/level-phone.png', fullPage: true })
  // 项目里没有能复核的 Bot 要说出来。
  await page.evaluate(() => { f.said.projects[0].reviewer_id = null; f.view.open() })
  await root.getByText('项目里没有 Claude Bot').waitFor()
  // One control per analyst, even when the same bot serves multiple projects.
  await page.evaluate(() => {
    for (const [slug, id] of [['other', 'cl'], ['third', 'lab']]) {
      const scope_id = f.said.projects[0].scope_id.replace('project:hub', 'project:' + slug)
      f.bots.find(b => b.id === id).projects.push(scope_id)
      f.said.projects.push({scope_id, analyst_id:id, reviewer_id:null})
    }
    f.view.open()
  })
  const lab = root.locator('[data-level-bot=lab]'), cl = root.locator('[data-level-bot=cl]')
  await cl.waitFor()
  assert.equal(await set('stop').count(), 2)
  assert.match(await root.innerText(), /场景图、third/)
  assert.match(await root.innerText(), /停训权限按 Bot 设置/)
  assert.equal(await lab.isChecked(), true)
  assert.equal(await cl.isChecked(), false)
  await cl.evaluate(e => e.click()); await saved(8)
  assert.deepEqual(await last(), ['PATCH', '/v1/bots/cl', { version: 1, research_tools: ['research.run.stop'] }])
  assert.equal(await cl.isChecked(), true)
  await lab.evaluate(e => e.click()); await saved(9)
  assert.deepEqual(await last(), ['PATCH', '/v1/bots/lab', { version: 4, research_tools: ['research.queue.submit'] }])
  assert.equal(await lab.isChecked(), false)
  assert.equal(await cl.isChecked(), true)
  assert.equal(await root.evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  assert.deepEqual(errors, [])
  console.log('PASS research level: levels, epochs, stop permission, nightly check, conflicts, phone')
} finally { await browser.close() }
