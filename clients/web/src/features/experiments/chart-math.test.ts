import { describe, expect, it } from 'vitest'
import { compact, extent, groupKeys, logTicks, nearest, smooth, stepExtent, ticks } from './chart-math'

describe('chart math', () => {
  it('smooths with debiasing and leaves weight 0 alone', () => {
    expect(smooth([1, 2, 3], 0)).toEqual([1, 2, 3])
    const smoothed = smooth([10, 10, 10], 0.9)
    smoothed.forEach((value) => expect(value).toBeCloseTo(10))
  })

  it('finds extents, skipping non-positive values on log scales', () => {
    const series = [{ id: 'a', label: 'a', steps: [0, 5], values: [-1, 4] }]
    expect(extent(series, false)).toEqual({ min: -1, max: 4 })
    expect(extent(series, true)).toEqual({ min: 2, max: 6 })
    expect(stepExtent(series)).toEqual({ min: 0, max: 5 })
    expect(extent([], false)).toBeNull()
  })

  it('chooses round ticks', () => {
    expect(ticks(0, 1)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1])
    expect(ticks(3, 97, 4)).toEqual([20, 40, 60, 80])
    expect(logTicks(0.001, 10)).toEqual([0.001, 0.01, 0.1, 1, 10])
  })

  it('finds the nearest step and formats values', () => {
    expect(nearest([0, 10, 20], 14)).toBe(1)
    expect(nearest([0, 10, 20], 16)).toBe(2)
    expect(nearest([], 3)).toBe(-1)
    expect(compact(0.123456)).toBe('0.1235')
    expect(compact(123456)).toBe('1.23e+5')
  })

  it('groups keys by prefix', () => {
    expect(groupKeys(['val/acc', 'loss', 'train/loss', 'train/acc'])).toEqual([
      ['', ['loss']],
      ['train', ['train/loss', 'train/acc']],
      ['val', ['val/acc']],
    ])
  })
})
