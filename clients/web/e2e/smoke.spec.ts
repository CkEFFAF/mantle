import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

test('mobile sign-in is usable and has no serious accessibility violations', async ({ page }) => {
  await page.route('**/v1/auth/config', (route) => route.fulfill({
    json: { bootstrap_required: false, registration_mode: 'open', mail_enabled: false, mfa_methods: ['totp'] },
  }))
  await page.route('**/v1/auth/session', (route) => route.fulfill({ status: 401, json: { error: { code: 'unauthenticated' } } }))
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await expect(page.getByLabel('Username or email')).toBeVisible()
  await expect(page.getByLabel('Password', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign in' })).toBeEnabled()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  const scan = await new AxeBuilder({ page }).analyze()
  expect(scan.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([])
})
