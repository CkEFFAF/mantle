import { createHash } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('M6 recovers lost acknowledgements and copies a device file back from the library', async ({ page, request, baseURL }) => {
  test.setTimeout(75_000)
  const { MANTLE_TEST_SOURCE: source, MANTLE_TEST_DIGEST: digest, MANTLE_TEST_FIXTURE_PASSWORD: password } = process.env
  if (!source || !digest || !password || !baseURL || !/^http:\/\/localhost:\d+$/.test(baseURL)) {
    throw new Error('Run with the loopback M6 pytest fixture')
  }
  const login = async (name: string) => {
    const response = await page.request.post('/v1/auth/login', { data: { login: name, password } })
    expect(response.status()).toBe(200)
  }
  await login('b03_owner')
  expect((await page.request.get('/v1/scopes')).status()).toBe(200)
  const keys: string[] = []
  const ranges: number[] = []
  const parts: string[] = []
  const uploads = new Set<string>()
  page.on('request', req => {
    const url = new URL(req.url())
    if (url.pathname.endsWith('/files/content')) ranges.push(Number(url.searchParams.get('offset')))
    if (req.method() === 'PUT' && url.pathname.includes('/parts/')) parts.push(url.pathname)
  })
  // Forward the real requests first. Drop only the replies after PostgreSQL commits.
  await page.route('**/v1/uploads', async route => {
    const response = await route.fetch({ maxRedirects: 0 })
    expect(response.status()).toBe(201)
    const { id } = await response.json()
    uploads.add(id)
    keys.push(route.request().headers()['idempotency-key'] ?? '')
    if (keys.length === 1) await route.abort('connectionreset')
    else await route.fulfill({ response })
  })
  let lostPart = false
  await page.route('**/v1/uploads/*/parts/1', async route => {
    const response = await route.fetch({ maxRedirects: 0 })
    expect(response.ok()).toBe(true)
    lostPart = true
    await route.abort('connectionreset')
  })
  async function save() {
    await page.goto('/files/' + source)
    await page.getByRole('button', { name: 'Copy to…' }).click()
    await page.getByRole('checkbox', { name: 'Copy to personal library' }).check()
    await page.getByRole('button', { name: 'Save to library', exact: true }).click()
  }
  await save()
  await expect.poll(() => keys.length).toBe(1)
  await expect(page.getByRole('button', { name: 'Save to library', exact: true })).toBeEnabled()
  await save()
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeVisible({ timeout: 20_000 })
  expect(lostPart).toBe(true)
  expect(keys).toHaveLength(2)
  expect(keys[0]).toBeTruthy()
  expect(keys[1] === keys[0]).toBe(true)
  expect(uploads.size).toBe(1)
  await save()
  const link = page.getByRole('link', { name: 'Open saved file' })
  await expect(link).toBeVisible({ timeout: 20_000 })
  const item = new URL(await link.getAttribute('href') ?? '', baseURL).searchParams.get('focus')
  expect(item).toBeTruthy()
  const root = '/v1/uploads/' + [...uploads][0] + '/parts/'
  expect(parts).toEqual([root + '1', root + '2'])
  const range = 2 * 1024 * 1024
  expect(ranges.sort((a, b) => a - b)).toEqual([0, range, 2 * range, 3 * range, 4 * range])
  const download = '/v1/library/' + item + '/content'
  const response = await page.request.get(download)
  expect(response.status()).toBe(200)
  const bytes = await response.body()
  expect(bytes.length).toBe(4 * range + 4)
  expect(createHash('sha256').update(bytes).digest('hex')).toBe(digest)
  // The request fixture has a different cookie jar from the browser context.
  const other = await request.post('/v1/auth/login', { data: { login: 'b03_other', password } })
  expect(other.status()).toBe(200)
  expect((await request.get(download)).status()).toBe(404)
  expect((await request.get('/v1/uploads/' + [...uploads][0])).status()).toBe(404)
  await link.click()
  await page.getByRole('button', { name: 'Send to device' }).click()
  const send = page.getByRole('button', { name: 'Confirm write to device' })
  await expect(send).toBeDisabled()
  await page.getByLabel('Target device').selectOption(source)
  const form = page.getByRole('region', { name: 'Send to device' })
  await expect(form.getByRole('combobox', { name: 'Folder', exact: true })).toHaveValue('/work')
  await expect(form.getByLabel('If the name is taken')).toHaveValue('fail')
  const filename = form.getByLabel('Name', { exact: true })
  await filename.fill('../misplaced')
  await expect(send).toBeDisabled()
  await filename.fill('notes.txt')
  await form.getByLabel('If the name is taken').selectOption('rename')
  const admitted = page.waitForResponse(r => r.url().endsWith('/v1/transfers/from-library'))
  await send.click()
  const accepted = await admitted
  expect(accepted.status()).toBe(202)
  const job = await accepted.json()
  expect(job.source_item).toBe(item)
  expect(job.source_device).toBeNull()
  expect(job.dest_device).toBe(source)
  expect(job.on_conflict).toBe('rename')
  await expect(page.getByText('Transfer queued')).toBeVisible()
  await page.getByRole('link', { name: 'View transfers' }).click()
  const transfer = page.getByRole('listitem').filter({ hasText: '/work/notes (1).txt' })
  await expect(transfer.getByText('Complete', { exact: true })).toBeVisible({ timeout: 20_000 })
  const url = '/v1/transfers/from-library/' + job.id
  expect((await request.get(url)).status()).toBe(404)
  const result = await (await page.request.get(url)).json()
  expect(result.content_hash).toBe(digest)
  expect(result.bytes_done).toBe(bytes.length)
  expect(result.manifest_sha256).toMatch(/^[0-9a-f]{64}$/)
})
