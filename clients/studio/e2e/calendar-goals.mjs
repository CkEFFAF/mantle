// D-06 live check: calendar feed link, .ics import, goal risk and check-in. Cleans up after itself.
export default async (page, { base, password, out }) => {
  const api = p => page.request.get(base + p).then(r => r.json())
  const stepUp = async () => {
    if (await page.locator('#vsu').isVisible().catch(() => false)) {
      await page.locator('#vsu').fill(password)
      await page.locator('#vstep button[type=submit]').click()
      await page.waitForTimeout(2500)
    }
  }
  await page.goto(base + '/studio/')
  await page.waitForTimeout(7000)
  await page.locator('#side').getByText('个人日常', { exact: true }).first().click()
  await page.waitForTimeout(3000)
  // 1. Subscription link.
  await page.locator('[data-act="dSync"]').first().click()
  await page.waitForTimeout(1500)
  await page.locator('[data-feedmk]').click()
  await page.waitForTimeout(2000)
  await stepUp()
  await page.locator('[data-feedurl] input').waitFor({ state: 'visible', timeout: 10000 })
  const url = await page.locator('[data-feedurl] input').inputValue()
  console.log('feed url shown:', /\/v1\/daily\/feeds\/[0-9a-f-]+\/mtl_cal_.+\.ics$/.test(url))
  const feed = await fetch(url)
  const body = await feed.text()
  console.log('feed fetch:', feed.status, (feed.headers.get('content-type') || '').split(';')[0], body.startsWith('BEGIN:VCALENDAR'))
  // 2. Import a small calendar.
  const ics = ['BEGIN:VCALENDAR', 'BEGIN:VEVENT', 'UID:e2e-check-1', 'SUMMARY:验收测试日程', 'DTSTART:20261228T020000Z', 'DTEND:20261228T030000Z', 'END:VEVENT', 'END:VCALENDAR'].join('\r\n')
  await page.locator('[data-icsfile]').setInputFiles({ name: 'e2e.ics', mimeType: 'text/calendar', buffer: Buffer.from(ics) })
  await page.waitForTimeout(3000)
  const cal = await api('/v1/daily/calendar?from=2026-12-28&to=2026-12-28&tz=Asia/Shanghai')
  console.log('imported event:', cal.events.some(e => e.title === '验收测试日程'))
  const again = await (await fetch(url)).text()
  console.log('feed has imported event:', again.includes('验收测试日程'))
  await page.locator('#vmodal [data-vclose]').first().click()
  // 3. Goal with a milestone: risk read-out and a check-in.
  const csrf = await page.evaluate(async () => (await (await fetch('/v1/auth/session')).json()).csrf_token)
  const h = { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' }
  const goal = await page.request.post(base + '/v1/daily/goals', { headers: h, data: { title: '验收测试目标', due: '2027-02-28' } }).then(r => r.json())
  await page.request.post(base + `/v1/daily/goals/${goal.id}/milestones`, { headers: h, data: { title: '验收里程碑', progress: 0.1 } })
  const goals = await api('/v1/daily/goals?tz=Asia/Shanghai')
  const g = goals.find(x => x.id === goal.id)
  console.log('goal risk:', g.days_left, g.expected_progress, g.late_days)
  await page.reload(); await page.waitForTimeout(7000)
  await page.locator('#side').getByText('个人日常', { exact: true }).first().click()
  await page.waitForTimeout(2500)
  await page.getByRole('tab', { name: '目标' }).first().click()
  await page.waitForTimeout(1000)
  await page.locator('[data-act="gSel"]').filter({ hasText: '验收测试目标' }).first().click().catch(() => {})
  await page.waitForTimeout(800)
  console.log('advice:', (await page.locator('.goals .kfollow span').first().innerText()).slice(0, 80))
  await page.locator('#wkIn').fill('验收：本周检查记录')
  await page.locator('[data-act="gWeek"]').click()
  await page.waitForTimeout(2000)
  console.log('checkin saved:', (await api('/v1/daily/checkins')).some(c => c.text === '验收：本周检查记录'))
  await page.screenshot({ path: out + '/calendar-goals.png' })
  // Cleanup: revoke the feed, delete the imported event and the goal.
  await page.request.delete(base + '/v1/daily/calendar-feed', { headers: h })
  console.log('feed after revoke:', (await fetch(url)).status)
  for (const e of cal.events.filter(e => e.title === '验收测试日程')) await page.request.delete(base + '/v1/daily/events/' + e.id, { headers: h })
  await page.request.delete(base + '/v1/daily/goals/' + goal.id, { headers: h })
}
