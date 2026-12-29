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
  const liveResearchVariant = id => ({idea:'idea',slug:id, side:id.startsWith('job'), title:'<img src=x onerror=alert(1)>'});
  const liveResearchOpenVariant = id => fixture.opened.push(id);
  const liveResearchOpenManual = code => fixture.opened.push(code);
  const item = (id, rank, state='queued') => ({
    id, rank, state, scope_id:fixture.scope, variant_id: id === 'b' ? 'a' : id,
    resources: { gpus:2 }, wait_seconds:90, remaining_seconds:240, run_id:'run',
    epoch:4, epochs:12, epochs_usual:false, gpu_indexes:[1], device_id:'gpu-box',
    course:{way:'flat',metric:'val/<i>m</i>',best_step:1,best_value:0.5,after_best:3},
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
      if (path.startsWith('/v1/devices?')) return {items:[{id:'gpu-box',name:'<b>SSG</b>'}]};
      if (path.startsWith('/v1/research/repos?')) {
        if (fixture.holdRepos) return new Promise((resolve,reject) => {
          fixture.holdRepos = false; fixture.resolveRepos = resolve; fixture.rejectRepos = reject;
        });
        if (fixture.failRepos) throw {status:503, message:'private-error'};
        return fixture.repos || [];
      }
      if (path === '/v1/research/stops?scope=' + encodeURIComponent(fixture.scope)) return fixture.stops || [];
      if (path !== '/v1/research/queue?scope=' + encodeURIComponent(fixture.scope)) throw new Error('scope');
      if (fixture.delay) return new Promise(resolve => {fixture.resolve = resolve; fixture.delay = false});
      if (fixture.fail) throw { status:fixture.fail, message:'private-error' };
      return fixture.data;
    },
    async req(method,path,body) {
      fixture.writes.push({method,path,body});
      if (method === 'PATCH' && path === '/v1/research/queue' && fixture.changed) {
        fixture.data.revision++;
        fixture.data.backfill = false;
        fixture.changed = false;
        throw {status:409, code:'state_conflict'};
      }
      if (path.endsWith('/stop')) {
        if (fixture.over) throw {status:404};
        fixture.stops = [{run_id:path.split('/').at(-2),state:'approved',created_at:new Date().toISOString()}];
      }
      if (method !== 'PUT') return {};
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
  fixture.menu = el => LIVE.queueMenu(el);
  fixture.load = () => liveQueueLoad(fixture.scope);
  liveQueueBind(); liveQueueBind();
  fixture.load();
`
const js = read('../src/app.js').replace('/*@LIVE@*/', () => read('../src/research-kept.js') + read('../src/research-queue.js')
  .replace("import('/studio/queue-parts.js?v=__QUEUE_TAG__')", () => '(async () => { ' + read('../src/queue-parts.js').replace('export function', 'function') + ' return { mountQueue } })()') + bridge)
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless:true })
try {
  const page = await browser.newPage({offline:true, serviceWorkers:'block', viewport:{width:1400,height:900}})
  const errors = []
  page.on('pageerror', e => {errors.push(e.message); console.error(e.stack)})
  page.setDefaultTimeout(3500)
  await page.route('**/*', route => route.abort())
  await page.setContent(shell)
  await page.addStyleTag({content:read('../src/app.css')})
  await page.addScriptTag({content:js})
  const panel = page.locator('[data-live-queue]')
  const rows = panel.locator('[data-qv]')
  const action = name => panel.locator('[data-rq="'+name+'"]')
  const order = () => rows.evaluateAll(list => list.map(row => row.dataset.qv))
  const writes = () => page.evaluate(() => fixture.writes)
  const load = () => page.evaluate(() => fixture.load())
  await panel.getByText('第 4/12 轮',{exact:false}).waitFor()
  assert.match(await panel.innerText(), /3 轮未提升 · 第 1 轮最佳/)
  assert.match(await panel.innerText(), /GPU 1/)
  assert.deepEqual(await order(), ['a','b','c'])
  assert.equal(await panel.locator('img').count(), 0)
  if (process.env.SHOTS) await panel.screenshot({path:process.env.SHOTS+'/queue.png'})
  assert.doesNotMatch(await panel.innerHTML(), /private-|edge-pool/)
  assert.match(await panel.innerText(), /预计等待 2 分钟/)
  await rows.nth(1).locator('button.qmain').click()
  await panel.locator('.qend .qmain').click()
  await action('manual').click()
  assert.deepEqual(await page.evaluate(() => fixture.opened), ['a','finished','M-02'])

  // Why each one waits, who takes work, how the last ones ended, and the three small changes.
  await page.evaluate(() => {
    const d = fixture.data
    Object.assign(d, { backfill:false, held:false, allowed_devices:['gpu-box'], devices:[
      {device_id:'gpu-box',online:true,gpus:2,free:0,spare_gpus:1,others:1},{device_id:'x-far-away',online:false,gpus:2,free:0}] })
    d.queued.forEach((row,i) => { row.waiting = ['no_card','offline','behind'][i] })
    d.recent = [{...d.recent[0], outcome:'failed', exit_code:1}, {...d.recent[0], id:'gone', outcome:'lost'}]
  })
  await load()
  await panel.locator('.qdev').getByText('<b>SSG</b>').waitFor()
  const said = await panel.innerText()
  for (const words of [/2 张都在用 · 1 张有别人/, /没在接活/, /等 2 张空卡/, /设备没在接活/, /等前面的/, /失败（退出码 1）/, /进程不在了/]) assert.match(said, words)
  await action('cancel').nth(1).click()
  assert.match(await page.evaluate(() => fixture.asked), /idea \/ a/)
  await action('again').last().click()
  await panel.locator('[data-rq-skip]').evaluate(el => el.click())
  await page.waitForFunction(() => fixture.writes.length === 3)
  assert.deepEqual(JSON.parse(JSON.stringify(await writes())), [
    {method:'DELETE', path:'/v1/research/queue/items/b'},
    {method:'POST', path:'/v1/research/queue/items/gone/requeue'},
    {method:'PATCH', path:'/v1/research/queue', body:{scope:'user:me/domain:research/project:first', backfill:true, revision:1}}])
  // Another client changed the device list. Reload on conflict without resending our copy.
  await page.evaluate(() => { fixture.changed = true; fixture.calls = [] })
  await panel.locator('[data-rq-skip]').evaluate(el => el.click())
  await page.waitForFunction(() => fixture.calls.some(p => p.includes('/queue?')))
  assert.equal(await panel.locator('[data-rq-skip]').isChecked(), false)
  assert.equal((await writes()).length, 4)
  assert.deepEqual((await writes()).at(-1).body, {scope:'user:me/domain:research/project:first', backfill:true, revision:1})
  await page.evaluate(() => { fixture.writes.length = 3 })
  // A run goes wherever its code is ready; tying it to one machine is a setting.
  await page.evaluate(() => {
    const [a,b,c] = fixture.data.queued
    a.resources = {gpus:1,gpu_mem_gb:6,workdirs:{'gpu-box':'/private-dir','x-far-away':'/w'}}
    b.resources = {gpus:1,gpu_mem_gb:6,device_id:'gpu-box',workdirs:{'gpu-box':'/private-dir'}}
    c.resources = {gpus:0,mode:'cpu',device_id:'gpu-box'}
  })
  await load()
  const homes = panel.locator('[data-rq-home]')
  assert.deepEqual(await homes.evaluateAll(list => list.map(n => [...n.options].map(o => (o.selected ? '*' : '') + o.text))), [
    ['*自动 · 2 台可跑','只在 <b>SSG</b>','只在 设备 r-away'], ['自动 · 1 台可跑','*只在 <b>SSG</b>']])
  assert.doesNotMatch(await panel.innerHTML(), /private-/)
  if (process.env.SHOTS) for (const width of ['','340px']) {
    await page.evaluate(width => { document.querySelector('[data-live-queue]').parentElement.style.width = width }, width)
    await panel.screenshot({path:`${process.env.SHOTS}/home${width}.png`})
  }
  await page.evaluate(() => { document.querySelector('[data-live-queue]').parentElement.style.width = '' })
  await homes.first().selectOption('x-far-away')
  await page.waitForFunction(() => fixture.writes.length === 4)
  await homes.last().selectOption('')
  await page.waitForFunction(() => fixture.writes.length === 5)
  assert.deepEqual(JSON.parse(JSON.stringify((await writes()).splice(3))), [
    {method:'PATCH', path:'/v1/research/queue/items/a', body:{device_id:'x-far-away'}},
    {method:'PATCH', path:'/v1/research/queue/items/b', body:{device_id:null}}])
  await page.evaluate(() => { fixture.writes.length = 3 })
  // A fixed commit has no list of folders: it goes to the GPU devices its repository is registered on, or to any.
  await page.evaluate(() => {
    const [a,b,c] = fixture.data.queued, code = repo => ({gpus:1,gpu_mem_gb:8,code:{repo,commit:'0'.repeat(40)}})
    fixture.repos = [{name:'both',device_id:'gpu-box'},{name:'both',device_id:'x-far-away'},{name:'both',device_id:'no-gpu'},{name:'one',device_id:'gpu-box'}]
    fixture.kept = fixture.data.allowed_devices
    fixture.data.allowed_devices = []
    a.resources = code('both'); b.resources = {...code('one'),device_id:'gpu-box'}; c.resources = code('nowhere')
  })
  await load()
  await homes.nth(2).waitFor()
  assert.deepEqual(await homes.evaluateAll(list => list.map(n => [...n.options].map(o => (o.selected ? '*' : '') + o.text))), [
    ['*自动 · 2 台可跑','只在 <b>SSG</b>','只在 设备 r-away'], ['自动 · 1 台可跑','*只在 <b>SSG</b>'], ['*自动 · 2 台可跑','只在 <b>SSG</b>','只在 设备 r-away']])
  await homes.first().selectOption('gpu-box')
  await page.waitForFunction(() => fixture.writes.length === 4)
  assert.deepEqual(JSON.parse(JSON.stringify((await writes()).at(-1))), {method:'PATCH', path:'/v1/research/queue/items/a', body:{device_id:'gpu-box'}})
  // A fresh lookup must replace old choices, even when it fails or finishes out of order.
  await page.evaluate(() => { fixture.holdRepos = true })
  await load()
  assert.equal(await rows.getByText('正在查询设备…').count(),3)
  assert.equal(await homes.count(),0)
  await page.evaluate(() => { fixture.failRepos = true })
  await load()
  await page.evaluate(() => fixture.resolveRepos(fixture.repos))
  assert.equal(await rows.getByText('查询失败，重试').count(),3)
  assert.equal(await homes.count(),0)
  assert.doesNotMatch(await panel.innerHTML(), /private-/)
  await page.evaluate(() => {
    fixture.failRepos = false
    fixture.holdRepos = true
    fixture.data.allowed_devices = ['x-far-away']
    fixture.data.queued[0].resources.code.repo = 'one'
  })
  await rows.first().getByText('查询失败，重试').click()
  await rows.first().getByText('正在查询设备…').waitFor()
  await load()
  await page.evaluate(() => fixture.rejectRepos({status:503}))
  await rows.first().getByText('无可选设备').waitFor()
  assert.equal(await rows.first().locator('[data-rq-home]').count(),0)
  const stalePin = rows.nth(1).locator('[data-rq-home]')
  assert.match(await stalePin.getAttribute('title'), /已固定的 <b>SSG<\/b> 不在候选设备中/)
  assert.deepEqual(await stalePin.evaluate(n => [...n.options].map(o => [o.text,o.disabled,o.selected])), [
    ['固定设备不可选 · <b>SSG</b>',true,true], ['自动 · 0 台可跑',false,false]])
  await stalePin.dispatchEvent('change')
  assert.equal((await writes()).length,4)
  await stalePin.selectOption('')
  await page.waitForFunction(() => fixture.writes.length === 5)
  assert.deepEqual((await writes()).at(-1), {method:'PATCH',path:'/v1/research/queue/items/b',body:{device_id:null}})
  await page.evaluate(() => {
    fixture.data.queued[0].resources.code.repo = 'both'
    fixture.writes.length = 3
    fixture.data.allowed_devices = fixture.kept
  })

  // What ended is one list, the newest first, with when it ended and how long it took; the rest unfolds.
  await page.evaluate(() => {
    const d = fixture.data, r = d.recent[0], day = n => { const t = new Date(); t.setDate(t.getDate() - n); t.setHours(0, 30, 0, 0); return t }
    const run = (id, n, mins, more) => { const to = day(n); return {...r, id, variant_id:id, outcome:'ok', exit_code:0, started_at:new Date(to - mins * 6e4).toISOString(), ended_at:to.toISOString(), ...more} }
    fixture.kept = d.recent
    d.recent = [run('older',1,480), run('newest',0,75,{outcome:'failed',exit_code:137}), run('dropped',2,0,{state:'cancelled',outcome:null,started_at:null,device_id:null}), ...Array.from({length:7}, (_, i) => run('past'+i, 10+i, 5))]
  })
  await load()
  const ends = panel.locator('.qlanes .qend')
  assert.equal(await ends.count(), 8)
  assert.match(await ends.nth(0).innerText(), /idea \/ newest[\s\S]*失败（退出码 137）[\s\S]*用时 1 小时 15 分钟[\s\S]*今天 00:30/)
  assert.match(await ends.nth(1).innerText(), /idea \/ older[\s\S]*已完成[\s\S]*用时 8 小时[\s\S]*昨天 00:30/)
  assert.match(await ends.nth(2).innerText(), /已取消[\s\S]*没有开始[\s\S]*\d\d-\d\d 00:30/)
  if (process.env.SHOTS) for (const width of ['','340px']) {
    await page.evaluate(width => { document.querySelector('[data-live-queue]').parentElement.style.width = width }, width)
    await panel.screenshot({path:`${process.env.SHOTS}/ended${width}.png`})
    await page.evaluate(() => { document.querySelector('[data-live-queue]').parentElement.style.width = '' })
  }
  await action('more').click()
  assert.equal(await ends.count(), 10)
  await action('more').click()
  assert.equal(await ends.count(), 8)
  await page.evaluate(() => { fixture.data.recent = fixture.kept })
  await load()

  // How many cards of each machine the experiments may take.
  const uses = panel.locator('[data-rq-use]')
  assert.deepEqual(await uses.evaluateAll(list => list.map(n => [n.dataset.rqUse, n.value, n.selectedOptions[0].text])), [['gpu-box','1','最多用 1 张'],['x-far-away','2','全部可用']])
  assert.deepEqual(await uses.first().locator('option').allInnerTexts(), ['全部可用','最多用 1 张','不派实验'])
  if (process.env.SHOTS) for (const width of ['','340px']) {
    await page.evaluate(width => { document.querySelector('[data-live-queue]').parentElement.style.width = width }, width)
    await panel.screenshot({path:`${process.env.SHOTS}/use${width}.png`})
  }
  await page.evaluate(() => { document.querySelector('[data-live-queue]').parentElement.style.width = '' })
  await uses.first().selectOption('2')
  await page.waitForFunction(() => fixture.writes.length === 4)
  await uses.last().selectOption('0')
  await page.waitForFunction(() => fixture.writes.length === 5)
  assert.deepEqual(JSON.parse(JSON.stringify((await writes()).splice(3))), [
    {method:'PATCH', path:'/v1/research/queue/devices/gpu-box', body:{spare_gpus:0}},
    {method:'PATCH', path:'/v1/research/queue/devices/x-far-away', body:{spare_gpus:2}}])
  await page.evaluate(() => { fixture.writes.length = 3 })
  await page.evaluate(() => { fixture.no = true })
  await action('cancel').first().click()
  assert.equal((await writes()).length, 3)
  await page.evaluate(() => { fixture.writes = []; fixture.data = fixture.snapshot(1,['a','b','c']) })
  await load()

  // The bots plan how each run uses a machine; the panel shows it and what a run waits for.
  await page.evaluate(() => {
    fixture.data.devices = [{device_id:'gpu-box',online:true,gpus:2,free:0}]
    const [a,b,c] = fixture.data.queued
    Object.assign(a, { waiting:'no_memory', wait_seconds:null, resources:{gpus:1,gpu_mem_gb:6,ram_gb:14,reason:'实测 5.2 GB'} })
    Object.assign(b, { waiting:'no_host', wait_seconds:null, resources:{mode:'cpu',gpus:0,cpus:8} })
    Object.assign(c, { waiting:'no_card', wait_seconds:null, resources:{gpus:1,min_mem_gb:12,device_id:'gpu-box'} })
  })
  await load()
  for (const words of [/显存不够，在等/, /1 张卡，要 6 GB 显存 · 内存 14 GB/, /CPU 或内存不够，在等/, /只用 CPU · 8 线程/, /等 1 张空卡/, /1 张卡 · 等 Bot 规划/]) assert.match(await panel.innerText(), words)
  assert.equal(await rows.nth(0).locator('[title="实测 5.2 GB"]').count(), 1)
  assert.doesNotMatch(await rows.nth(0).innerText(), /等 Bot 规划/)
  assert.match(await rows.nth(2).innerText(), /等 Bot 规划/)
  await page.evaluate(() => { fixture.writes = []; fixture.data = fixture.snapshot(1,['a','b','c']) })
  await load()

  // Where a run is shows as tags: one colour per machine and per card, CPU in grey, none shared between the two groups.
  await page.evaluate(() => {
    const d = fixture.data, r = d.running[0]
    d.devices = [{device_id:'gpu-box',online:true,gpus:2,free:0},{device_id:'gpu-two',online:true,gpus:2,free:0}]
    d.running = [r, {...r,id:'r2',gpu_indexes:[0]}, {...r,id:'r3',device_id:'gpu-two',gpu_indexes:[0,1],resources:{gpus:2,gpu_mem_gb:7.5}},
      {...r,id:'r4',device_id:'gpu-two',gpu_indexes:[],resources:{gpus:0}}]
  })
  await load()
  const tags = await panel.locator('.qtags').evaluateAll(list => list.map(n => [...n.querySelectorAll('.qtag')].map(t => ({ text:t.textContent, color:getComputedStyle(t).color }))))
  assert.deepEqual(tags.map(t => t.map(x => x.text)), [['<b>SSG</b>','GPU 1'],['<b>SSG</b>','GPU 0'],['设备 pu-two','GPU 0','GPU 1'],['设备 pu-two','CPU']])
  const [one, two, three, four] = tags.map(t => t.map(x => x.color))
  assert.equal(one[0], two[0]); assert.equal(three[0], four[0]); assert.equal(two[1], three[1]); assert.equal(one[1], three[2])
  assert.equal(new Set([one[0], three[0], one[1], two[1], four[1]]).size, 5)
  assert.equal(await panel.locator('.qdev .qtag').first().evaluate(n => getComputedStyle(n).color), one[0])
  if (process.env.SHOTS) for (const theme of ['light','dark']) for (const width of ['','340px']) {
    await page.evaluate(([theme,width]) => { document.documentElement.dataset.theme = theme; document.querySelector('[data-live-queue]').parentElement.style.width = width }, [theme,width])
    await panel.screenshot({path:`${process.env.SHOTS}/tags-${theme}${width}.png`})
  }
  await page.evaluate(() => { delete document.documentElement.dataset.theme; document.querySelector('[data-live-queue]').parentElement.style.width = ''; fixture.data = fixture.snapshot(1,['a','b','c']) })
  await load()

  // A running item is stopped from its row, after a question, also with an unsent order; the row says so until it is gone.
  await page.evaluate(() => {
    const d = fixture.data, r = d.running[0]
    d.devices = [{device_id:'gpu-box',online:true,gpus:2,free:0},{device_id:'gpu-two',online:false,gpus:2,free:0}]
    d.running = [{...r,run_id:'run1'}, {...r,id:'r2',run_id:'run2',device_id:'gpu-two'}, {...r,id:'r3',run_id:null,state:'dispatching'}]
  })
  await load()
  const halt = panel.locator('[data-rq-stop]')
  assert.deepEqual(await halt.evaluateAll(l => l.map(n => n.disabled)), [false,false,true])
  await action('down').first().click()
  await page.evaluate(() => { fixture.no = true })
  await halt.first().click()
  assert.match(await page.evaluate(() => fixture.asked), /停止「idea \/ active」？\n现在第 4 轮。.*检查点和指标保留/)
  assert.deepEqual(await writes(), [])
  await page.evaluate(() => { fixture.no = false; fixture.over = true })
  await halt.first().click()
  await page.waitForFunction(() => fixture.writes.length === 1)
  await page.waitForFunction(() => !document.querySelector('[data-rq-stop]').disabled)
  await page.evaluate(() => { fixture.over = false; fixture.writes = [] })
  await halt.first().click()
  await panel.getByText('正在停止…').waitFor()
  await load()
  assert.deepEqual(await halt.evaluateAll(l => l.map(n => n.disabled)), [true,false,true])
  assert.deepEqual(await order(), ['b','a','c'])
  assert.deepEqual(JSON.parse(JSON.stringify(await writes())), [{method:'POST', path:'/v1/research/runs/run1/stop',
    body:{scope:'user:me/domain:research/project:first', queue_item_id:'active', reason:'所有者在队列里停止'}}])
  if (process.env.SHOTS) for (const width of ['','340px']) {
    await page.evaluate(width => { document.querySelector('[data-live-queue]').parentElement.style.width = width }, width)
    await panel.screenshot({path:`${process.env.SHOTS}/stop${width}.png`})
  }
  await page.evaluate(() => { document.querySelector('[data-live-queue]').parentElement.style.width = '' })
  await halt.nth(1).click()
  assert.match(await page.evaluate(() => fixture.asked), /没有回应，要等它恢复连接才会停/)
  // Without anyone pressing anything, the row leaves once the process is gone.
  await page.evaluate(() => { fixture.stops = [{run_id:'run1',state:'delivered',created_at:new Date().toISOString()}] })
  await load()
  await page.evaluate(() => { fixture.data.running = fixture.data.running.slice(1) })
  await page.waitForFunction(() => document.querySelectorAll('[data-rq-stop]').length === 2, null, {timeout:9000})
  await action('reset').click()
  await page.evaluate(() => { fixture.stops = []; fixture.writes = []; fixture.data = fixture.snapshot(1,['a','b','c']) })
  await load()

  // Side jobs are one folded line, outside the counts and the order; a run on a silent machine is not called running.
  await page.evaluate(() => {
    const d = fixture.data, r = d.running[0], w = d.queued[0]
    d.devices = [{device_id:'gpu-box',online:true,gpus:2,free:0},{device_id:'gpu-two',online:false,gpus:2,free:0}]
    d.running = [r, {...r,id:'r2',device_id:'gpu-two'}, {...r,id:'j1',variant_id:'job1',epoch:null}, {...r,id:'j2',variant_id:'job1',epoch:null,device_id:'gpu-two'}]
    d.queued = ['a','j3','b','c'].map((id,i) => ({...w,id,rank:i,variant_id:id === 'j3' ? 'job2' : id}))
    d.recent = [d.recent[0], {...d.recent[0],id:'j4',variant_id:'job1'}]
  })
  await load()
  const lanes = panel.locator('.qlanes'), side = panel.locator('.qside')
  assert.match(await lanes.innerText(), /运行中 1 失联 1/)
  assert.match(await lanes.innerText(), /失联，最后报到第 4 轮/)
  assert.doesNotMatch(await lanes.innerText(), /job/)
  assert.equal(await lanes.getByText('预计剩余',{exact:false}).count(), 1)
  assert.match(await side.locator('summary').innerText(), /后台任务\s*运行中 1 · 失联 1 · 排队 1 · 最近完成 1/)
  assert.equal(await side.locator('.qrow').first().isVisible(), false)
  await side.locator('summary').click()
  await load()
  assert.equal(await side.locator('.qrow:not(.qend)').count(), 3)
  assert.equal(await side.locator('.qend').count(), 1)
  assert.ok(await side.locator('.qrow').first().isVisible())
  // Failed refresh must block writes from both lanes, including delayed change events.
  await page.evaluate(() => { fixture.fail = 503 })
  await load()
  assert.match(await panel.getByRole('alert').innerText(), /请刷新/)
  for (const selector of ['[data-rq=again]', '[data-rq=cancel]', '[data-rq-use]', '[data-rq-skip]']) {
    const disabled = await panel.locator(selector).evaluateAll(els => els.map(el => el.disabled))
    assert.ok(disabled.length && disabled.every(Boolean), selector)
  }
  await panel.locator('[data-rq-skip]').dispatchEvent('change')
  await panel.locator('[data-rq-use]').first().dispatchEvent('change')
  assert.deepEqual(await writes(), [])
  await page.evaluate(() => { fixture.fail = 0 })
  await action('refresh').click()
  assert.ok(await side.locator('[data-rq=again]').isEnabled())
  assert.ok(await panel.locator('[data-rq-skip]').isEnabled())
  if (process.env.SHOTS) await panel.screenshot({path:process.env.SHOTS+'/side.png'})
  await side.locator('summary').click()
  await lanes.locator('[data-rq=down]').first().click()
  assert.deepEqual(await lanes.locator('[data-qv]').evaluateAll(l => l.map(n => n.dataset.qv)), ['b','a','c'])
  assert.doesNotMatch(await panel.locator('.qbar').innerText(), /job/)
  await action('commit').click()
  assert.deepEqual((await writes()).pop().body.item_ids, ['b','j3','a','c'])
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
  // Only what a person moved is marked, and the bar says it in one line instead of listing the whole queue.
  assert.deepEqual(await panel.locator('.qdrag.moved').evaluateAll(l => l.map(n => n.dataset.qv)), ['c'])
  assert.match(await rows.first().innerText(), /原第 3 位/)
  assert.match(await panel.locator('.qbar').innerText(), /移动了 1 项\s*c\s*3 → 1/)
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

  // A long queue: one press to the front, and a drag that scrolls by itself to either end.
  await page.evaluate(() => { fixture.kept = fixture.data; fixture.data = fixture.snapshot(9, Array.from({length:30}, (_, i) => 'n' + i)); document.querySelector('[data-live-queue]').parentElement.style.width = '' })
  await action('reset').click()
  await load()
  const ids = Array.from({length:30}, (_, i) => 'n' + i), sent = (await writes()).length
  await action('top').nth(20).click()
  assert.deepEqual(await order(), ['n20', ...ids.filter(x => x !== 'n20')])
  assert.deepEqual(await panel.locator('.qdrag.moved').evaluateAll(l => l.map(n => n.dataset.qv)), ['n20'])
  assert.ok(await action('top').first().isDisabled())
  await action('top').nth(12).click()
  assert.match(await panel.locator('.qbar').innerText(), /移动了 2 项/)
  // The right-click menu offers the same, and the end of the queue.
  const offer = await page.evaluate(() => { const m = fixture.menu(document.querySelector('[data-qv=n5]')); m.find(x => x.name === '移到最后').run(); return m.map(x => x.name + (x.off ? '×' : '')) })
  assert.deepEqual(offer, ['打开变体档案','移到最前','移到最后','取消排队×'])
  assert.equal((await order()).at(-1), 'n5')
  if (process.env.SHOTS) { await rows.first().scrollIntoViewIfNeeded(); await page.waitForTimeout(3000); await page.screenshot({path:process.env.SHOTS+'/order-top.png'}) }
  assert.ok((await panel.locator('.qbar').boundingBox()).height < 60)
  if (process.env.SHOTS) for (const [theme,width] of [['light',''],['dark',''],['light','340px']]) {
    await page.evaluate(([theme,width]) => { document.documentElement.dataset.theme = theme; document.querySelector('[data-live-queue]').parentElement.style.width = width }, [theme,width])
    await page.screenshot({path:`${process.env.SHOTS}/order-${theme}${width}.png`})
  }
  await page.evaluate(() => { delete document.documentElement.dataset.theme; document.querySelector('[data-live-queue]').parentElement.style.width = '' })
  await action('reset').click()
  const view = await panel.evaluate(el => { let n = el; while (n && !(/auto|scroll/.test(getComputedStyle(n).overflowY) && n.scrollHeight > n.clientHeight)) n = n.parentElement; const r = n.getBoundingClientRect(); return {top:r.top,bottom:Math.min(r.bottom,innerHeight)} })
  const pull = async (id, y, first) => {
    const row = panel.locator(`[data-qv="${id}"]`)
    await row.scrollIntoViewIfNeeded()
    const at = await row.boundingBox(), x = at.x + 60
    await page.mouse.move(x, at.y + 20)
    await page.mouse.down()
    await page.mouse.move(x, at.y + 28, {steps:3})
    await page.mouse.move(x, y, {steps:6})
    // Chrome repeats dragover under a still pointer; the driver does not, so it is nudged here.
    for (let i = 0; i < 120; i++) {
      await page.mouse.move(x + i % 2, y)
      await page.waitForTimeout(25)
      const end = await panel.locator(`[data-qv="${first ? 'n0' : 'n29'}"]`).boundingBox()
      if (first ? end.y > view.top + 30 : end.y + end.height < view.bottom - 30) break
    }
    await page.waitForTimeout(200)
    await page.mouse.move(x, y)
    const end = await panel.locator(`[data-qv="${first ? 'n0' : 'n29'}"]`).boundingBox()
    await page.mouse.move(x, first ? end.y + 4 : end.y + end.height - 4, {steps:3})
    await page.mouse.up()
  }
  await pull('n25', view.top + 12, true)
  assert.deepEqual(await order(), ['n25', ...ids.filter(x => x !== 'n25')])
  await action('reset').click()
  await pull('n3', view.bottom - 12, false)
  assert.deepEqual(await order(), [...ids.filter(x => x !== 'n3'), 'n3'])
  await action('reset').click()
  assert.equal((await writes()).length, sent)
  await page.evaluate(() => { fixture.data = fixture.kept })
  await load()
  await action('down').first().click()

  // A response from before the PUT must not rewind a successful submission.
  await page.evaluate(() => {fixture.delay=true;fixture.old=fixture.data;fixture.pending=fixture.load()})
  await action('commit').click()
  await page.evaluate(async () => {fixture.resolve(fixture.old);await fixture.pending})
  assert.deepEqual(await order(), ['d','c','a'])
  assert.equal(await panel.locator('.qbar').count(),0)

  // How far it is comes with the queue. An unstated total says so; a job that is no training says neither.
  const running = async more => {
    await page.evaluate(more => { fixture.calls=[]; Object.assign(fixture.data.running[0], {remaining_seconds:null}, more) }, more)
    await load()
    return panel.locator('.qrow').first().innerText()
  }
  assert.match(await running({epochs:100,epochs_usual:true,course:{way:'down',metric:'m',best_step:2,best_value:1,after_best:5}}), /第 4\/约 100 轮/)
  assert.match(await panel.locator('.qcourse').innerText(), /2 轮未提升，在变差 · 第 2 轮最佳/)
  assert.deepEqual(await page.evaluate(() => fixture.calls.filter(p => !p.includes('/queue?'))), ['/v1/research/stops?scope=user%3Ame%2Fdomain%3Aresearch%2Fproject%3Afirst'])
  assert.match(await running({epochs:null,course:{way:'up',metric:'m',best_step:4,best_value:1,after_best:0}}), /第 4 轮/)
  assert.equal(await panel.locator('.qcourse').count(), 0)
  assert.match(await running({epoch:null,course:null,gpu_indexes:[],resources:{gpus:0}}), /运行中/)
  assert.match(await panel.locator('.qrow').first().textContent(), /CPU/)

  // Prefer fresh names from the queue even when a previous response populated the cache.
  await page.evaluate(() => {
    fixture.calls = []
    fixture.data.devices = [{device_id:'gpu-box',name:'<new>',online:true,gpus:2,free:1}]
  })
  await load()
  assert.equal(await panel.locator('.qdev .qtag').innerText(), '<new>')
  assert.deepEqual(await page.evaluate(() => fixture.calls.filter(p => p.startsWith('/v1/devices?'))), [])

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
  // A full row at every width: the name stays readable, and no text lies under the buttons.
  await page.evaluate(() => {
    fixture.fail = 0
    fixture.data = fixture.snapshot(9,['scene-graph-net-s2020-long','locenc-hyp','c'])
    Object.assign(fixture.data, { devices:[{device_id:'gpu-box',online:true,gpus:2,free:0},{device_id:'x-far-away',online:true,gpus:2,free:0}] })
    for (const row of fixture.data.queued) Object.assign(row, { waiting:'spare', wait_seconds:null,
      resources:{gpus:1,gpu_mem_gb:12.5,cpus:2,ram_gb:7,mode:'shared',workdirs:{'gpu-box':'/w','x-far-away':'/w'}} })
    const box = document.createElement('div')
    box.id = 'wide'; box.style.cssText = 'position:fixed;inset:0 auto 0 0;z-index:9999;overflow:auto;background:var(--surface)'
    document.body.append(box)
  })
  await load()
  await page.evaluate(() => { document.getElementById('wide').innerHTML = document.querySelector('[data-live-queue]').outerHTML })
  for (const width of [340,460,560,660,680,760,900,1010,1300]) {
    const bad = await page.evaluate(width => {
      const box = document.getElementById('wide'); box.style.width = width + 'px'
      const shown = el => { const r = document.createRange(); r.selectNodeContents(el); return r.getBoundingClientRect() }
      return [...box.querySelectorAll('.qdrag')].flatMap(row => {
        const name = row.querySelector('.qt b'), act = row.querySelector('.qact').getBoundingClientRect(), n = name.getBoundingClientRect(), out = []
        if (n.width < Math.min(110, name.scrollWidth)) out.push('name ' + n.width)
        for (const el of row.querySelectorAll('.qw>*')) { const r = shown(el); if (r.width && r.right > act.left + 1) out.push('under buttons ' + el.textContent) ; if (r.width && r.left < n.right && r.right > n.left && r.top < n.bottom - 1 && r.bottom > n.top + 1) out.push('over name') }
        const at = row.querySelector('.qpos').getBoundingClientRect(), t = row.querySelector('.qt').getBoundingClientRect()
        if (at.right > t.left || at.bottom < t.top || at.top > t.bottom) out.push('number apart')
        if (act.right > row.getBoundingClientRect().right + 1) out.push('buttons outside')
        return out
      })
    }, width)
    if (process.env.SHOTS) await page.locator('#wide').screenshot({path:`${process.env.SHOTS}/queue-${width}.png`})
    assert.deepEqual(bad, [], 'at ' + width)
  }
  assert.deepEqual(errors,[])
  console.log('PASS research queue: drag, draft, revisions, conflicts, scope isolation and docking')
} finally {
  await browser.close()
}
