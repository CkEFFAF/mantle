import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import type { APIRequestContext, Page } from '@playwright/test'

const password = 'Cobalt river garden fixture'
const adminEmail = 'owner@mantle.example.test'
const guestEmail = 'guest@mantle.example.test'

async function fixtureMail(request: APIRequestContext, address: string, subject: string): Promise<string> {
  await expect.poll(async () => {
    const result = await request.get('/fixture/mail', { params: { address, subject } })
    return result.status()
  }).toBe(200)
  const result = await request.get('/fixture/mail', { params: { address, subject } })
  return (await result.json() as { text: string }).text
}

async function register(page: Page, username: string, email: string, setup: boolean, invite?: string) {
  await page.goto(setup ? '/setup' : '/signup')
  await page.getByLabel('Username', { exact: true }).fill(username)
  await page.getByLabel('Email address', { exact: true }).fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  if (invite !== undefined) await page.getByLabel('Invitation code', { exact: true }).fill(invite)
  await expect(page.getByRole('slider')).toBeVisible()
  await page.getByRole('button', { name: 'Send an email code' }).click()
  const mail = await fixtureMail(page.request, email, 'Mantle registration challenge')
  const code = /\b\d{6}\b/.exec(mail)?.[0]
  expect(code).toBeDefined()
  await page.getByLabel('Email code').fill(code ?? '')
  await page.getByRole('button', { name: setup ? 'Create the first administrator' : 'Create an account', exact: true }).click()
}

async function signIn(page: Page, username: string) {
  await page.goto('/login')
  await page.getByLabel('Username or email').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
}

async function confirmPassword(page: Page) {
  const dialog = page.getByRole('dialog', { name: 'Verify your identity' })
  await dialog.getByLabel('Password', { exact: true }).fill(password)
  await dialog.getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(dialog).toBeHidden()
}

test('registered accounts enroll, share, approve and revoke a device through the real gateway', async ({ page, browser }) => {
  await register(page, 'journey_owner', adminEmail, true)
  await expect(page.getByText('Your account is ready. You can sign in.')).toBeVisible()
  await signIn(page, 'journey_owner')
  await expect(page.getByRole('heading', { name: 'Devices', exact: true })).toBeVisible()
  const secondTab = await page.context().newPage()
  const [original, refreshed] = await Promise.all([
    page.request.get('/v1/auth/session'),
    secondTab.request.get('/v1/auth/session'),
  ])
  expect(original.ok()).toBe(true)
  expect(refreshed.ok()).toBe(true)
  expect((await refreshed.json() as { csrf_token: string }).csrf_token)
    .toBe((await original.json() as { csrf_token: string }).csrf_token)
  await secondTab.close()

  await page.getByRole('link', { name: 'Admin', exact: true }).click()
  await expect(page.getByText('Service dependencies')).toBeVisible()
  const settings = page.getByRole('heading', { name: 'Instance settings' }).locator('..')
  await settings.getByLabel('Registration mode').selectOption('invite')
  await settings.getByRole('button', { name: 'Save' }).click()
  await confirmPassword(page)
  await expect(settings.getByLabel('Registration mode')).toHaveValue('invite')
  await page.getByRole('button', { name: 'Create registration invitation' }).click()
  const inviteNotice = page.getByText('Save this now. It is shown once.').locator('..')
  const registrationCode = await inviteNotice.locator('code').innerText()
  await inviteNotice.getByRole('button', { name: 'Done' }).click()
  await expect(inviteNotice).toBeHidden()

  const guestContext = await browser.newContext({ locale: 'en-US' })
  const guest = await guestContext.newPage()
  try {
    await register(guest, 'journey_guest', guestEmail, false, registrationCode)
    await expect(guest.getByText('Check your email to verify your account.')).toBeVisible()
    const mail = await fixtureMail(guest.request, guestEmail, 'Verify your Mantle email')
    const link = /http:\/\/localhost:\d+\/verify-email#token=[A-Za-z0-9_-]+/.exec(mail)?.[0]
    expect(link).toBeDefined()
    await guest.goto(link ?? '/verify-email')
    await guest.getByRole('button', { name: 'Confirm', exact: true }).click()
    await expect(guest.getByText('Email address verified.')).toBeVisible()
    await signIn(guest, 'journey_guest')
    await guest.getByRole('link', { name: 'Account security' }).click()
    await guest.getByRole('button', { name: 'Set up authenticator' }).click()
    await confirmPassword(guest)
    const seed = await guest.getByText('Enter this setup key', { exact: false }).locator('..').locator('code').innerText()
    const otp = await guest.request.post('/fixture/totp', { data: { seed } })
    expect(otp.ok()).toBe(true)
    await guest.getByLabel('Authenticator code').fill((await otp.json() as { code: string }).code)
    await guest.getByRole('button', { name: 'Confirm', exact: true }).click()
    const recoveryNotice = guest.getByText('Save this now. It is shown once.').locator('..')
    const recovery = await recoveryNotice.locator('code').first().innerText()
    await recoveryNotice.getByRole('button', { name: 'Done' }).click()
    await guest.getByRole('button', { name: 'Sign out' }).click()
    await signIn(guest, 'journey_guest')
    await expect(guest.getByRole('heading', { name: 'Verify your identity' })).toBeVisible()
    await guest.getByRole('link', { name: 'Mantle' }).click()
    await expect(guest.getByRole('heading', { name: 'Verify your identity' })).toBeVisible()
    await guest.getByRole('button', { name: 'Use a recovery code' }).click()
    await guest.getByLabel('Recovery code', { exact: true }).fill(recovery)
    await guest.getByRole('button', { name: 'Confirm', exact: true }).click()
    await expect(guest.getByRole('heading', { name: 'Devices', exact: true })).toBeVisible()

    await page.getByRole('link', { name: 'Devices', exact: true }).click()
    await page.getByRole('button', { name: 'Enroll a device' }).click()
    const enroll = page.getByRole('dialog', { name: 'Enroll a device' })
    await enroll.getByLabel('Device name (optional)').fill('Journey workstation')
    await enroll.getByRole('button', { name: 'Generate enrollment' }).click()
    await confirmPassword(page)
    const enrollmentLink = await enroll.getByLabel('One-time enrollment link').inputValue()
    const token = new URLSearchParams(new URL(enrollmentLink).hash.slice(1)).get('token')
    const device = await page.request.post('/fixture/device', { data: { token } })
    expect(device.status()).toBe(201)
    await enroll.getByRole('button', { name: 'Done' }).click()
    await page.getByRole('main').getByRole('link', { name: 'Journey workstation' }).click()
    await expect(page.getByRole('heading', { name: 'Inventory' })).toBeVisible()
    await expect(page.getByRole('main').getByText('Online', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Create device invitation' }).click()
    const sharingLink = await page.getByLabel('Share link', { exact: true }).inputValue()
    await guest.goto(sharingLink)
    await guest.getByRole('button', { name: 'Accept device invitation' }).click()
    await expect(guest.getByText('Awaiting owner approval')).toBeVisible()
    await page.getByRole('button', { name: 'Approve access' }).click()
    await expect(page.getByText('Access granted', { exact: true })).toBeVisible()
    await guest.getByRole('link', { name: 'Devices', exact: true }).click()
    await expect(guest.getByRole('main').getByRole('link', { name: 'Journey workstation' })).toBeVisible()
    const scan = await new AxeBuilder({ page }).analyze()
    expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
    const shared = page.getByRole('heading', { name: 'Device sharing' }).locator('..')
    await shared.getByRole('button', { name: 'Edit access' }).click()
    await shared.getByLabel('Revocation grace period in seconds').fill('0')
    const saved = page.waitForResponse((response) => response.request().method() === 'PATCH' && response.url().includes('/v1/grants/'))
    await shared.getByRole('button', { name: 'Save', exact: true }).click()
    expect((await saved).ok()).toBe(true)
    await shared.getByRole('button', { name: 'Revoke', exact: true }).click()
    await expect(page.getByText('Access revoked', { exact: true })).toBeVisible()
    await expect(guest.getByRole('main').getByRole('link', { name: 'Journey workstation' })).toHaveCount(0, { timeout: 12_000 })

    await page.getByRole('link', { name: 'Account security', exact: true }).click()
    await page.getByLabel('Token name').fill('Journey retry token')
    let lostResponse = false
    await page.route('**/v1/tokens', async (route) => {
      if (route.request().method() !== 'POST' || lostResponse) {
        await route.continue()
        return
      }
      lostResponse = true
      const first = await route.fetch()
      expect(first.status()).toBe(201)
      await route.abort('failed')
    })
    await page.getByRole('button', { name: 'Create access token' }).click()
    await confirmPassword(page)
    await expect(page.getByText('The request could not be completed.')).toBeVisible()
    await page.getByRole('button', { name: 'Create access token' }).click()
    await confirmPassword(page)
    await expect(page.getByText('The token has already been created.', { exact: false })).toBeVisible()
    await expect(page.getByText('Journey retry token', { exact: true })).toHaveCount(1)
  } finally {
    await guestContext.close()
  }
})
