import { describe, expect, it } from 'vitest'
import { roleFor } from './animal'
import { choreography } from './motion'
import { cell } from './painting'
import { change } from './updates'
import { contain, countdown, floatingBox, limits, ordered, reorder, shortcuts, position, readPreferences, remember } from './state'

describe('desk assistant', () => {
  it('repairs saved shortcuts without duplicates or unrecognized actions and supports moving both ways', () => {
    const initial = ordered(['note', 'note', null, 'url', 'focus'])
    expect(initial).toHaveLength(shortcuts.length)
    expect(initial.slice(0, 4)).toEqual(['note', 'focus', 'ask', 'approvals'])
    const moved = reorder(initial, 'note', 4)
    expect(moved[4]).toBe('note')
    expect(reorder(moved, 'note', -1)).toEqual(initial)
  })

  it('clamps positions on resize and keeps controls and bubbles within the screen', () => {
    for (const [width, height] of [[1440, 900], [900, 500], [390, 844], [320, 568]] as const) {
      const box = limits(width, height, width <= 680)
      for (const x of [-100, 0, width / 2, width * 2]) {
        for (const y of [-100, 0, height / 2, height * 2]) {
          const point = contain({ x, y }, box)
          const restored = position(remember(point, box), box, 0, false)
          expect(restored.x).toBeCloseTo(point.x)
          expect(restored.y).toBeCloseTo(point.y)
          const panel = floatingBox(point, box, Math.min(318, width - 16), 344)
          expect(panel.top).toBeGreaterThanOrEqual(8)
          expect(panel.left).toBeGreaterThanOrEqual(8)
          expect(panel.left + Math.min(318, width - 16)).toBeLessThan(width)
          expect(panel.top + 344).toBeLessThan(height)
        }
      }
    }
  })

  it('keeps the figure square and clear of the chat pane and mobile navigation', () => {
    const desktop = limits(1024, 768, false)
    expect(desktop.size).toBe(90)
    expect(position(undefined, desktop, 318, false)).toEqual({ x: 592, y: 658 })
    expect(position(undefined, desktop, 56, false).x).toBe(854)
    const mobile = limits(390, 420, true, 60)
    expect(mobile.size).toBe(68)
    expect(position(undefined, mobile, 0, true)).toEqual({ x: 306, y: 276 })
  })

  it('discards malformed preferences and impossible coordinates', () => {
    const key = 'test-assistant'
    try {
      localStorage.setItem(key, '{broken')
      expect(readPreferences(key)).toEqual({ hidden: false, quiet: false })
      localStorage.setItem(key, '{"hidden":1,"quiet":true,"desktop":{"x":8,"y":-1},"phone":{"x":1,"y":0}}')
      expect(readPreferences(key)).toMatchObject({ quiet: true, hidden: false, phone: { x: 1, y: 0 }, desktop: undefined })
    } finally { localStorage.removeItem(key) }
  })

  it('counts down against a deadline without showing a negative time', () => {
    expect(countdown(1500000, 0)).toBe('25:00')
    expect(countdown(1500000, 1)).toBe('25:00')
    expect(countdown(1500000, 1494000)).toBe('00:06')
    expect(countdown(1500000, 1594000)).toBe('00:00')
  })

  it('announces actual changes and never treats a missing item as complete', () => {
    const previous = [{ id: 'run', status: 'running' }]
    expect(change(previous, [])).toBeUndefined()
    expect(change([], previous)).toBeUndefined()
    expect(change(previous, previous)).toBeUndefined()
    for (const status of ['finished', 'done', 'failed', 'crashed', 'waiting']) {
      expect(change(previous, [{ id: 'run', status }])).toEqual({ id: 'run', status })
    }
  })

  it('finishes putting props down and respects a reduced-motion preference', () => {
    expect(choreography(7, 'lab').enter.map(([f]) => f)).toEqual([5, 4, 0, 8, 9, 10])
    expect(choreography(11, 'working').enter.map(([f]) => f)).toEqual([9, 8, 0, 4, 5, 6])
    expect(choreography(12, 'idle').enter[0]?.[0]).toBe(13)
    expect(choreography(12, 'lab', true)).toEqual({ enter: [[10, 0]], loop: [] })
    expect(choreography(8, 'lifted').enter).toEqual([[14, 100]])
  })

  it('lets actions settle, keeps props on reversals, and replays on request', () => {
    const sleep = choreography(10, 'focus')
    expect(sleep.enter.map(([id]) => id)).toEqual([9, 8, 0, 13, 12])
    expect(sleep.enter.reduce((total, [, ms]) => total + ms, 0)).toBeGreaterThanOrEqual(2400)
    expect(sleep.loop).toEqual([])
    expect(choreography(9, 'lab').enter.map(([id]) => id)).toEqual([9, 10])
    expect(choreography(5, 'working').enter.map(([id]) => id)).toEqual([5, 6])
    expect(choreography(10, 'lab', false, true).enter.map(([id]) => id)).toEqual([9, 8, 0, 8, 9, 10])
    expect(choreography(3, 'idle').enter.map(([id]) => id)).toEqual([2, 1, -1])
    const rest = choreography(-1, 'idle')
    expect(rest.enter).toEqual([[-1, 1550]])
    expect(rest.loop.slice(0, 4).map(([id]) => id)).toEqual([1, 2, 1, -1])
    expect(rest.loop.every(([, ms]) => ms >= 500)).toBe(true)
    expect(choreography(2, 'idle').loop).toEqual(rest.loop)
    expect(choreography(2, 'idle', true)).toEqual({ enter: [[-1, 0]], loop: [] })
    for (const action of ['working', 'lab'] as const) {
      expect(choreography(-1, action).loop.every(([, ms]) => ms >= 1200)).toBe(true)
    }
  })

  it('holds the same drawing for repeated gestures and selects each partner’s own tools', () => {
    expect(cell('mantle', -1)).toBe(-1)
    expect(cell('lab', 8)).toBe(cell('lab', 9))
    expect(cell('research', 7)).toBe(2)
    expect(cell('code', 7)).toBe(10)
    expect(cell('chat', 15)).toBe(15)
  })

  it('distinguishes animal companions by role, then by name', () => {
    expect(roleFor('general', '代码助手')).toBe('code')
    expect(roleFor('general', '日常')).toBe('chat')
    expect(roleFor('research')).toBe('research')
    expect(roleFor('实验员')).toBe('lab')
    expect(roleFor('code')).toBe('code')
  })
})
