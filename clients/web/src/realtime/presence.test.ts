import { afterEach, expect, test, vi } from 'vitest'
import { presenceQueue } from './presence'

afterEach(() => { vi.useRealTimers() })

test('typing immediately after joining sends the latest cursor after the heartbeat window', () => {
  vi.useFakeTimers()
  const send = vi.fn()
  const channel = 'conversation:a'
  const queue = presenceQueue(send)
  queue.update(channel, 'reading')
  vi.advanceTimersByTime(80)
  queue.update(channel, 'typing', 2)
  vi.advanceTimersByTime(260)
  queue.update(channel, 'typing', 7)
  vi.advanceTimersByTime(160)
  expect(send).toHaveBeenCalledTimes(1)
  vi.advanceTimersByTime(250)
  expect(send).toHaveBeenCalledTimes(2)
  expect(send).toHaveBeenLastCalledWith(JSON.stringify({ op: 'presence', ch: channel, activity: 'typing', cursor: 7 }))
})

test('revoking a channel or disconnecting cancels queued activity with no replay on reconnect', () => {
  vi.useFakeTimers()
  const send = vi.fn()
  const queue = presenceQueue(send)
  for (const ch of ['document:a', 'document:b']) {
    queue.update(ch, 'reading')
    queue.update(ch, 'editing')
  }
  queue.forget('document:a')
  vi.advanceTimersByTime(1000)
  expect(send).toHaveBeenCalledTimes(3)
  expect(send).toHaveBeenLastCalledWith(JSON.stringify({ op: 'presence', ch: 'document:b', activity: 'editing' }))
  queue.update('document:b', 'reading')
  queue.clear()
  queue.update('document:b', 'editing')
  vi.advanceTimersByTime(1000)
  expect(send).toHaveBeenCalledTimes(4)
})
