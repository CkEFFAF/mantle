import { defineConfig, devices } from '@playwright/test'

const gateway = process.env.MANTLE_WEB_E2E_URL
const baseURL = gateway ?? 'http://127.0.0.1:4173'
const channel = process.env.MANTLE_WEB_BROWSER_CHANNEL

export default defineConfig({
  testDir: './e2e',
  timeout: 45_000,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  use: { baseURL, locale: 'en-US', channel, trace: 'retain-on-failure' },
  webServer: gateway ? undefined : {
    command: 'npm run dev -- --port 4173 --strictPort',
    url: baseURL,
    reuseExistingServer: false,
  },
  projects: [
    { name: 'smoke', testMatch: 'smoke.spec.ts', use: { ...devices['Pixel 7'], defaultBrowserType: 'chromium' } },
    { name: 'workspace', testMatch: 'm2.spec.ts', use: { ...devices['Desktop Chrome'] } },
    { name: 'journey', testMatch: 'm1.spec.ts', use: { ...devices['Desktop Chrome'] } },
    { name: 'm6-journey', testMatch: 'm6-journey.spec.ts', use: { ...devices['Desktop Chrome'], trace: 'off' } },
    { name: 'm2-journey', testMatch: 'm2-journey.spec.ts', use: { ...devices['Desktop Chrome'] } },
  ],
})
