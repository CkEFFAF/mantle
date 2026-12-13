import { expect } from '@playwright/test'
import type { Locator, TestInfo } from '@playwright/test'

// Sample browser frame callbacks, not monitor refreshes. Keep the measurements
// separate from the deterministic virtualization checks on shared CI runners.
export async function sampleScroll(viewport: Locator, name: string, test: TestInfo) {
  const sample = await viewport.evaluate(async (element) => {
    const step = 32
    const frames = 180
    const frame = () => new Promise<number>((resolve) => requestAnimationFrame(resolve))
    element.scrollTop = element.scrollHeight * 0.45
    // Allow for dynamic row measurement before recording the scroll.
    for (let i = 0; i < 24; i++) await frame()
    const start = element.scrollTop
    const intervals: number[] = []
    const begin = await frame()
    let last = begin
    for (let i = 0; i < frames; i++) {
      element.scrollTop += step
      const now = await frame()
      intervals.push(now - last)
      last = now
    }
    const sorted = [...intervals].sort((a, b) => a - b)
    return {
      frames, step, offset: Math.round(element.scrollTop - start),
      viewport: [window.innerWidth, window.innerHeight],
      fps: Number((frames * 1000 / (last - begin)).toFixed(2)),
      p95Ms: Number(sorted[Math.ceil(frames * 0.95) - 1]?.toFixed(2)),
      over25Ms: intervals.filter((delta) => delta > 25).length,
      rendered: element.querySelectorAll('[data-index], tbody tr').length,
    }
  })
  const result = JSON.stringify({ name, ...sample })
  await test.attach(name, { body: result, contentType: 'application/json' })
  console.log(result)
  expect(sample.offset).toBeGreaterThan(2000)
  expect(sample.rendered).toBeGreaterThan(1)
  expect(sample.rendered).toBeLessThan(80)
}
