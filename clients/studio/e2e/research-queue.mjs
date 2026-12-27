// Run the live queue inside the frozen docking shell, without a server or network.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const shell = read('../../../docs/design/prototypes/research-workspace.html')
  .replace(/<(style|script)>[\s\S]*?<\/\1>/g, '').replace(/<link[^>]*>/g, '')
const bridge = `
  const LIVE = { on:false };
  S.ws = 'research'; S.lay.research = G('queue'); S.asst = false;
  const fixture = window.fixture = { scope:'user:me/domain:research/project:first', calls:[], writes:[], opened:[] };
  const liveResearchScope = () => fixture.scope;
  const liveResearchVariant = id => ({idea:'idea',slug:id, title:'<img src=x onerror=alert(1)>'});
  const liveResearchOpenVariant = id => fixture.opened.push(id);
  const liveResearchOpenManual = code => fixture.opened.push(code);
  const item = (id, rank, state='queued') => ({
    id, rank, state, scope_id:fixture.scope, variant_id: id === 'b' ? 'a' : id,
    resources: { gpus:2 }, wait_seconds:90, remaining_seconds:240, run_id:'run',
    workdir:'private-dir', env:{hidden:'private-env'}, command:'private-command', note:'private-note'
  });
  fixture.snapshot = (revision, ids) => ({
    revision, scope_id:fixture.scope, running:[item('active',0,'running')],
    queued: ids.map((id,i) => item(id,i)), recent:[item('finished',0,'done')]
  });
  fixture.data = fixture.snapshot(1,['a','b','c']);
  const API = {
    async get(path) {
      fixture.calls.push(path);
      if (path === '/v1/research/runs/run') return {experiment_id:'run',variant_id:'active',queue_item_id:'wrong'};
      if (path === '/v1/experiments/run') return {id:'run',config:{epochs:12}};
      if (path === '/v1/experiments/run/metrics') return [{key:'epoch_seconds',last_step:3}];
      if (path.startsWith('/v1/devices?')) return {items:[{id:'gpu-box',name:'<b>SSG</b>'}]};
      if (path !== '/v1/research/queue?scope=' + encodeURIComponent(fixture.scope)) throw new Error('scope');
      if (fixture.delay) return new Promise(resolve => {fixture.resolve = resolve; fixture.delay = false});
      if (fixture.fail) throw { status:fixture.fail, message:'private-error' };
      return fixture.data;
    },
    async req(method,path,body) {
      fixture.writes.push({method,path,body});
      if (method !== 'PUT') { if (fixture.fail) throw {status:fixture.fail}; return {}; }
      if (fixture.conflict) {
        fixture.data = fixture.snapshot(3,['a','d','c']);
        fixture.conflict = false;
        throw {status:409, code:'state_conflict'};
      }
      if (fixture.fail) throw {status:fixture.fail, message:'private-error'};
      fixture.data = fixture.snapshot(body.revision+1,body.item_ids);
      return fixture.data;
    }
  };
  globalThis.uiAsk = async text => { fixture.asked = text; return !fixture.no };
  PANEL_EXTRA.queue = liveQueuePanel;
  fixture.reset = liveQueueReset;
  fixture.load = () => liveQueueLoad(fixture.scope);
  liveQueueBind(); liveQueueBind();
  fixture.load();
`
const js = read('../src/app.js').replace('/*@LIVE@*/', () => read('../src/research-kept.js') + read('../src/research-queue.js')
  .replace("import('/studio/queue-parts.js?v=__QUEUE_TAG__')", () => '(async () => { ' + read('../src/queue-parts.js').replace('export function', 'function').replace("import('/studio/desk-windows.js?v=__WINDOWS_TAG__')", () => '(async () => { ' + read('../src/desk-windows.js').replaceAll('export function', 'function') + ' return { movable } })()') + ' return { mountQueue } })()') + bridge)
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless:true })
try {
  const page = await browser.newPage({offline:true, serviceWorkers:'block', viewport:{width:1400,height:900}})
  const errors = []
  page.on('pageerror', e => {errors.push(e.message); console.error(e.stack)})
  page.setDefaultTimeout(3500)
  await page.route('**/*', route => route.abort())
  await page.setContent(shell)
  await page.addStyleTag({content:read('../src/app.css')})
  await page.addStyleTag({content:read('../src/desk.css')})
  await page.addScriptTag({content:js})
  const panel = page.locator('[data-live-queue]')
  const rows = panel.locator('[data-qv]')
  const action = name => panel.locator('[data-rq="'+name+'"]')
  const order = () => rows.evaluateAll(list => list.map(row => row.dataset.qv))
  const writes = () => page.evaluate(() => fixture.writes)
  const load = () => page.evaluate(() => fixture.load())
  await panel.getByText('第 4/12 轮',{exact:false}).waitFor()
  assert.deepEqual(await order(), ['a','b','c'])
  assert.equal(await panel.locator('img').count(), 0)
  assert.doesNotMatch(await panel.innerHTML(), /private-|edge-pool/)
  assert.match(await panel.innerText(), /预计等待 2 分钟/)
  await rows.nth(1).locator('button.qmain').click()
  await panel.locator('.lk-var').click()
  await action('manual').click()
  assert.deepEqual(await page.evaluate(() => fixture.opened), ['a','finished','M-02'])

  // Why each one waits, who takes work, how the last ones ended, and the three small changes.
  await page.evaluate(() => {
    const d = fixture.data
    Object.assign(d, { backfill:false, held:false, allowed_devices:['gpu-box'], devices:[
      {device_id:'gpu-box',online:true,gpus:2,free:0},{device_id:'x-far-away',online:false,gpus:2,free:0}] })
    d.queued.forEach((row,i) => { row.waiting = ['no_card','offline','behind'][i] })
    d.recent = [{...d.recent[0], outcome:'failed', exit_code:1}, {...d.recent[0], id:'gone', outcome:'lost'}]
  })
  await load()
  await panel.getByText('<b>SSG</b>').waitFor()
  const said = await panel.innerText()
  for (const words of [/2 张都在用/, /没在接活/, /等 2 张空卡/, /设备没在接活/, /等前面的/, /失败（退出码 1）/, /进程不在了/]) assert.match(said, words)
  await action('cancel').nth(1).click()
  assert.match(await page.evaluate(() => fixture.asked), /idea \/ a/)
  await action('again').last().click()
  await panel.locator('[data-rq-skip]').evaluate(el => el.click())
  await page.waitForFunction(() => fixture.writes.length === 3)
  assert.deepEqual(JSON.parse(JSON.stringify(await writes())), [
    {method:'DELETE', path:'/v1/research/queue/items/b'},
    {method:'POST', path:'/v1/research/queue/items/gone/requeue'},
    {method:'PATCH', path:'/v1/research/queue', body:{scope:'user:me/domain:research/project:first', backfill:true, allowed_devices:['gpu-box']}}])
  await page.evaluate(() => { fixture.no = true })
  await action('cancel').first().click()
  assert.equal((await writes()).length, 3)
  await page.evaluate(() => { fixture.writes = []; fixture.data = fixture.snapshot(1,['a','b','c']) })
  await load()

  // Each run says how it uses a machine, and a person can change that in a window of its own.
  await page.evaluate(() => {
    fixture.data.devices = [{device_id:'gpu-box',online:true,gpus:2,free:0}]
    const [a,b,c] = fixture.data.queued
    Object.assign(a, { waiting:'no_memory', wait_seconds:null, resources:{mode:'shared',gpus:1,gpu_mem_gb:6,ram_gb:14} })
    Object.assign(b, { waiting:'no_host', wait_seconds:null, resources:{mode:'cpu',gpus:0,cpus:8} })
    Object.assign(c, { waiting:'no_card', wait_seconds:null, resources:{gpus:1,min_mem_gb:12,device_id:'gpu-box'} })
  })
  await load()
  for (const words of [/显存不够，在等/, /共用 6 GB · 内存 14 GB/, /CPU 或内存不够，在等/, /只用 CPU · 8 线程/, /等 1 张空卡/, /独占 1 张卡/]) assert.match(await panel.innerText(), words)
  await action('need').nth(2).click()
  const need = page.getByRole('dialog', {name:/资源/})
  const seen = () => need.locator('label:visible input').evaluateAll(list => list.map(i => i.name))
  assert.deepEqual(await seen(), ['gpus','min_mem_gb','cpus','ram_gb'])
  await need.getByRole('button', {name:'共用一张卡'}).click()
  assert.deepEqual(await seen(), ['gpu_mem_gb','max_per_card','gpus','cpus','ram_gb'])
  await need.getByRole('button', {name:'保存'}).click()
  assert.match(await need.getByRole('alert').innerText(), /每张卡要多少显存/)
  assert.equal((await writes()).length, 0)
  await need.locator('[name=gpu_mem_gb]').fill('6.5')
  await need.locator('[name=max_per_card]').fill('3')
  await need.locator('[name=ram_gb]').fill('14')
  await page.evaluate(() => {fixture.fail=422})
  await need.getByRole('button', {name:'保存'}).click()
  await need.getByText('填的数不合适', {exact:false}).waitFor()
  await page.evaluate(() => {fixture.fail=0})
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT})
  await load()
  await need.getByRole('button', {name:'保存'}).click()
  await need.waitFor({state:'detached'})
  assert.deepEqual(JSON.parse(JSON.stringify((await writes()).at(-1))), {method:'PATCH', path:'/v1/research/queue/items/c',
    body:{mode:'shared', device_id:'gpu-box', gpu_mem_gb:6.5, max_per_card:3, gpus:1, cpus:null, ram_gb:14}})
  await action('need').first().click()
  await page.keyboard.press('Escape')
  assert.equal(await need.count(), 0)
  await page.evaluate(() => { fixture.writes = []; fixture.data = fixture.snapshot(1,['a','b','c']) })
  await load()

  // Distinct queue entries can share a variant. No network writes before commit.
  await action('down').first().click()
  assert.deepEqual(await order(), ['b','a','c'])
  await action('reset').click()
  await rows.last().dragTo(rows.first(), {targetPosition:{x:20,y:3}})
  assert.deepEqual(await order(), ['c','a','b'])
  await load()
  assert.deepEqual(await order(), ['c','a','b'])
  assert.deepEqual(await writes(), [])
  await page.locator('[data-act=fsOn]').first().click()
  assert.equal(await panel.locator('xpath=ancestor::*[@role="dialog"]').count(),1)
  await page.keyboard.press('Escape')
  assert.deepEqual(await order(), ['c','a','b'])
  await action('commit').click()
  assert.deepEqual(await writes(), [{method:'PUT', path:'/v1/research/queue/order',
    body:{scope:'user:me/domain:research/project:first', revision:1, item_ids:['c','a','b']}}])
  assert.equal(await panel.locator('.qbar').count(),0)

  // The server dispatched b, inserted d and changed the ordering. Reuse is explicit.
  await action('up').last().click()
  await page.evaluate(() => {fixture.conflict=true})
  await action('commit').click()
  await action('restore').waitFor()
  assert.deepEqual(await order(), ['a','d','c'])
  assert.match(await panel.innerText(), /原草稿.*已离队/)
  await action('restore').click()
  assert.deepEqual(await order(), ['c','d','a'])
  assert.equal((await writes()).length,2)
  await action('commit').click()
  assert.deepEqual((await writes())[2].body, {
    scope:'user:me/domain:research/project:first',revision:3,item_ids:['c','d','a']})
  await panel.evaluate(el => {el.parentElement.style.width='340px'})
  assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth))
  await action('down').first().click()
  await page.evaluate(() => {fixture.fail=503})
  await action('commit').click()
  assert.ok(await action('commit').isDisabled())
  assert.doesNotMatch(await panel.innerHTML(), /private-/)
  await page.evaluate(() => {fixture.fail=0})
  await action('refresh').click()
  assert.deepEqual(await order(), ['d','c','a'])
  assert.ok(await action('commit').isEnabled())

  // A response from before the PUT must not rewind a successful submission.
  await page.evaluate(() => {fixture.delay=true;fixture.old=fixture.data;fixture.pending=fixture.load()})
  await action('commit').click()
  await page.evaluate(async () => {fixture.resolve(fixture.old);await fixture.pending})
  assert.deepEqual(await order(), ['d','c','a'])
  assert.equal(await panel.locator('.qbar').count(),0)

  await page.evaluate(() => {
    fixture.calls=[]
    fixture.data.running[0].remaining_seconds=null
  })
  await load()
  assert.deepEqual(await page.evaluate(() => fixture.calls.filter(p => !p.includes('/queue?'))), ['/v1/research/runs/run'])
  assert.doesNotMatch(await panel.innerText(), /第 4\/12 轮/)

  await page.evaluate(async () => {
    const old = fixture.data
    fixture.delay = true
    const pending = fixture.load()
    fixture.scope = 'user:me/domain:research/project:second'
    fixture.reset()
    fixture.data = {...fixture.snapshot(0,[]), running:[], recent:[]}
    await fixture.load()
    fixture.resolve(old)
    await pending
  })
  assert.deepEqual(await order(), [])
  assert.equal(await panel.locator('.qbar').count(),0)
  assert.match(await panel.innerText(), /暂无记录/)
  await page.evaluate(() => {fixture.data.queued = fixture.snapshot(1,['x']).queued;fixture.data.queued[0].scope_id = 'other'})
  await load()
  assert.deepEqual(await order(), [])
  assert.equal(await panel.getByRole('alert').count(),1)
  await page.evaluate(() => {fixture.fail=403})
  await load()
  assert.match(await panel.innerText(), /不可用/)
  assert.deepEqual(errors,[])
  console.log('PASS research queue: drag, draft, revisions, conflicts, scope isolation and docking')
} finally {
  await browser.close()
}
