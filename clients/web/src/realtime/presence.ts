export type Activity = 'reading' | 'typing' | 'editing'
export type Presence = {
  users: { id: string; self: boolean; activity: Activity; cursor?: number | null }[]
  bots: { id: string; stage: string }[]
}

export function readPresence(frame: { users?: unknown; bots?: unknown }): Presence | undefined {
  if (!Array.isArray(frame.users) || !Array.isArray(frame.bots)) return
  return {
    users: frame.users.filter((user) => user && typeof user.id === 'string' && typeof user.self === 'boolean'
      && ['reading', 'typing', 'editing'].includes(user.activity) && (user.cursor == null || Number.isInteger(user.cursor))),
    bots: frame.bots.filter((bot) => bot && typeof bot.id === 'string' && typeof bot.stage === 'string'),
  }
}

/** Preserve the latest change even when it follows a heartbeat within the server's 500 ms window. */
export function presenceQueue(send: (frame: string) => void) {
  const entries = new Map<string, { last: number; timer?: number }>()
  function forget(ch: string) {
    window.clearTimeout(entries.get(ch)?.timer)
    entries.delete(ch)
  }
  return {
    update(ch: string, activity: Activity, cursor?: number) {
      const prior = entries.get(ch)
      window.clearTimeout(prior?.timer)
      function flush() {
        entries.set(ch, { last: performance.now() })
        send(JSON.stringify({ op: 'presence', ch, activity, cursor }))
      }
      const delay = prior ? 750 - (performance.now() - prior.last) : 0
      if (prior && delay > 0) prior.timer = window.setTimeout(flush, delay)
      else flush()
    },
    forget,
    clear() { for (const ch of entries.keys()) forget(ch) },
  }
}
