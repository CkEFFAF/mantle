import type { Page } from '@playwright/test'

// Start at keydown in the browser. Wait one frame after the controls become
// visible, without counting Playwright round trips or a remote query.
export async function sampleShortcut(page: Page, target: 'open' | '/tasks' | '/inbox') {
  const timer = await page.evaluateHandle((path) => {
    const result = { ms: -1 }
    const ready = () => {
      if (path === 'open') {
        return document.querySelector('[role=combobox]:focus')?.getClientRects().length
      }
      const tab = document.querySelector('[data-mobile-tabs] a[aria-current=page]')
      const control = document.querySelector(path === '/tasks' ? 'select' : '#inbox-title')
      return location.pathname === path && tab?.getAttribute('href') === path && control?.getClientRects().length
    }
    function begin(event: KeyboardEvent) {
      if (path === 'open' ? !event.ctrlKey || event.key !== 'k' : event.key !== 'Enter') return
      document.removeEventListener('keydown', begin, true)
      const started = performance.now()
      const tick = () => {
        if (!ready()) return void requestAnimationFrame(tick)
        requestAnimationFrame(() => { result.ms = Number((performance.now() - started).toFixed(1)) })
      }
      requestAnimationFrame(tick)
    }
    document.addEventListener('keydown', begin, true)
    return result
  }, target)
  try {
    await page.keyboard.press(target === 'open' ? 'Control+k' : 'Enter')
    await page.waitForFunction((sample) => sample.ms >= 0, timer, { timeout: 5000 })
    return await timer.evaluate((sample) => sample.ms)
  } finally {
    await timer.dispose()
  }
}
