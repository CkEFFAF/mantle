import { presenceQueue, readPresence } from './presence'
import type { Activity, Presence } from './presence'

export type Connection = 'connecting' | 'live' | 'offline'
export type EventFrame = {
  channel: string
  cursor: string
  type: string
  payload: Record<string, unknown>
  delta?: string
  ownerKind?: string
  ownerId?: string
  scopeId?: string
  trust?: string
}

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

function parse(event: MessageEvent): Record<string, unknown> | null {
  if (typeof event.data !== 'string') return null
  try {
    const value: unknown = JSON.parse(event.data)
    return object(value) ? value : null
  } catch {
    return null
  }
}

export function connectEvents(callbacks: {
  reauthorize?: () => Promise<boolean>
  presence?: (channel: string, state: Presence) => void
  event: (frame: EventFrame) => void
  refresh: (channel: string) => void
  revoke: (channel: string) => void
  status: (state: Connection) => void
}) {
  const endpoint = new URL('/v1/ws', location.href)
  endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:'
  const cursors = new Map<string, string>()
  let channels = new Set<string>()
  let socket: WebSocket | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  let attempt = 0
  let closed = false
  const presence = presenceQueue((frame) => {
    if (socket?.readyState === WebSocket.OPEN) socket.send(frame)
  })

  function subscriptions(op: 'subscribe' | 'unsubscribe', names: Iterable<string>) {
    if (socket?.readyState !== WebSocket.OPEN) return
    const items = [...names].map((name) => op === 'subscribe' ? { name, cursor: cursors.get(name) } : { name })
    if (items.length) socket.send(JSON.stringify({ op, channels: items }))
  }

  function open() {
    if (closed) return
    const client = new WebSocket(endpoint)
    socket = client
    client.onopen = () => {
      if (socket !== client) return
      attempt = 0
      callbacks.status('live')
      subscriptions('subscribe', channels)
    }
    client.onmessage = (event) => {
      if (socket !== client) return
      const frame = parse(event)
      const channel = frame?.ch
      if (!frame || typeof channel !== 'string' || !channels.has(channel)) return
      if (channel === 'transfers' && frame.type === 'transfer.progress') {
        // Ephemeral owner-only hint. Never apply data or cursors supplied with it.
        callbacks.refresh(channel)
        return
      }
      if (frame.type === 'presence') {
        const state = readPresence({ users: frame.users, bots: frame.bots })
        if (state) callbacks.presence?.(channel, state)
        return
      }
      if (frame.op === 'subscribed') {
        if (typeof frame.seq === 'string' && !cursors.has(channel)) cursors.set(channel, frame.seq)
        callbacks.refresh(channel)
        return
      }
      if (frame.op === 'revoked') {
        presence.forget(channel)
        channels.delete(channel)
        cursors.delete(channel)
        callbacks.revoke(channel)
        return
      }
      if (frame.op === 'resync') {
        cursors.delete(channel)
        callbacks.refresh(channel)
        subscriptions('subscribe', [channel])
        return
      }
      if (typeof frame.type !== 'string' || typeof frame.seq !== 'string' || !object(frame.data)
        || !object(frame.data.payload) || cursors.get(channel) === frame.seq) return
      callbacks.event({
        channel, cursor: frame.seq, type: frame.type, payload: frame.data.payload,
        ownerKind: typeof frame.data.owner_kind === 'string' ? frame.data.owner_kind : undefined,
        ownerId: typeof frame.data.owner_id === 'string' ? frame.data.owner_id : undefined,
        scopeId: typeof frame.data.scope_id === 'string' ? frame.data.scope_id : undefined,
        trust: typeof frame.data.trust === 'string' ? frame.data.trust : undefined,
        delta: typeof frame.data.delta === 'string' ? frame.data.delta : undefined,
      })
      cursors.set(channel, frame.seq)
    }
    client.onclose = async ({ code }) => {
      if (socket !== client || closed) return
      presence.clear()
      callbacks.status('offline')
      if (code === 4401) {
        if (channels.has('transfers')) callbacks.revoke('transfers')
        if (!await callbacks.reauthorize?.() || socket !== client || closed) return
      }
      const delay = Math.min(1_000 * 2 ** attempt, 12_000)
      attempt += 1
      retry = setTimeout(open, delay)
    }
  }

  callbacks.status('connecting')
  open()
  return {
    heartbeat(ch: string, activity: Activity, cursor?: number) {
      if (channels.has(ch) && socket?.readyState === WebSocket.OPEN) {
        presence.update(ch, activity, cursor)
      }
    },
    setChannels(names: string[]) {
      const next = new Set(names)
      const removed = [...channels].filter((name) => !next.has(name))
      const added = [...next].filter((name) => !channels.has(name))
      channels = next
      subscriptions('unsubscribe', removed)
      for (const channel of removed) {
        presence.forget(channel)
        cursors.delete(channel)
      }
      subscriptions('subscribe', added)
    },
    close() {
      closed = true
      presence.clear()
      clearTimeout(retry)
      if (socket) {
        socket.onclose = null
        socket.onmessage = null
        socket.onopen = null
        socket.close()
        socket = null
      }
    },
  }
}
