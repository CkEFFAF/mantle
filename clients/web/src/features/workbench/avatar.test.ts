import { describe, expect, it } from 'vitest'
import { automationKind } from './avatar'

describe('bot automation badges', () => {
  it('maps trigger kinds onto scheduled, reminder and event badges', () => {
    expect(automationKind('schedule')).toBe('schedule')
    expect(automationKind('absence')).toBe('remind')
    expect(automationKind('event')).toBe('event')
    expect(automationKind('webhook')).toBe('event')
    expect(automationKind('manual')).toBeNull()
  })
})
