import { hashKey, useQueryClient } from '@tanstack/react-query'
import type { InfiniteData, QueryClient, QueryKey } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import type { Presence } from '../../realtime/presence'
import { connectEvents } from '../../realtime/socket'
import type { Connection, EventFrame } from '../../realtime/socket'
import { m2Key, messageKey } from './queries'
import type { ChatMessage } from './queries'

export function appendMessageDelta(message: ChatMessage, start: number, end: number, delta: string) {
  if (message.status !== 'streaming') return message
  const block = message.content[0]
  const previous = block && typeof block.text === 'string' ? block.text : ''
  const length = [...previous].length
  if (end <= length) return message
  if (start !== length || [...delta].length !== end - start) return null
  return { ...message, content: [{ type: 'text', text: previous + delta }] }
}

function applyDelta(query: QueryClient, user: string, id: string, frame: EventFrame) {
  const { message_id: messageId, start, end } = frame.payload
  if (typeof messageId !== 'string' || typeof start !== 'number' || typeof end !== 'number'
      || typeof frame.delta !== 'string') return false
  const key = messageKey(user, id)
  const delta = frame.delta
  let applied = false
  query.setQueryData<InfiniteData<ChatMessage[]>>(key, (data) => {
    if (!data) return data
    const pages = data.pages.map((page) => page.map((message) => {
      if (message.id !== messageId) return message
      const updated = appendMessageDelta(message, start, end, delta)
      applied = updated !== null
      return updated ?? message
    }))
    return applied ? { ...data, pages } : data
  })
  return applied
}

export function queryRefresher(query: QueryClient) {
  const active = new Map<string, { dirty: boolean }>()
  async function request(queryKey: QueryKey) {
    const id = hashKey(queryKey)
    const current = active.get(id)
    if (current) {
      current.dirty = true
      return
    }
    const refresh = { dirty: false }
    const filters = { queryKey, exact: true }
    active.set(id, refresh)
    try {
      while (active.get(id) === refresh) {
        const cached = query.getQueryCache().find(filters)
        const alreadyFetching = cached?.isActive() && cached.state.fetchStatus !== 'idle'
        refresh.dirty = false
        const invalidation = query.invalidateQueries(filters, { cancelRefetch: false })
        // TanStack resolves invalidation immediately when a request is paused.
        const paused = cached?.isActive() && cached.state.fetchStatus === 'paused'
          ? cached.promise : undefined
        await Promise.allSettled([invalidation, paused])
        // Fetching an older page can replace the current read without updating its first page.
        const paginated = cached?.isActive() && cached.state.fetchStatus === 'idle'
          && cached.state.fetchMeta?.fetchMore !== undefined
        if (!alreadyFetching && !refresh.dirty && !paginated) break
      }
    } finally {
      if (active.get(id) === refresh) active.delete(id)
    }
  }
  return {
    request,
    forget(key: QueryKey) { active.delete(hashKey(key)) },
    close() { active.clear() },
  }
}

export function messageRefresher(query: QueryClient, user: string) {
  const history = queryRefresher(query)
  const request = (id: string) => history.request(messageKey(user, id))
  return {
    request,
    delta(id: string, frame: EventFrame) {
      // A pending history response can overwrite a delta applied to the cache.
      const status = query.getQueryState(messageKey(user, id))?.fetchStatus
      if (status === 'fetching' || status === 'paused'
        || !applyDelta(query, user, id, frame)) return request(id)
    },
    forget(id: string) { history.forget(messageKey(user, id)) },
    close: history.close,
  }
}

export function useWorkbenchEvents(user: string, watched: string[], discardDraft: (id: string) => void, publish: (event: EventFrame) => void, inbox: boolean, watchedBots: string[]) {
  const query = useQueryClient()
  const navigate = useNavigate()
  const [connection, setConnection] = useState<Connection>('connecting')
  const [presence, setPresence] = useState<Record<string, Presence>>({})
  const activity = useRef(new Map<string, { cursor: number; expiry: number }>())
  const events = useRef<ReturnType<typeof connectEvents> | null>(null)

  useEffect(() => {
    const usage = ['usage-totals', 'usage-cards', 'usage-limits']
    const history = messageRefresher(query, user)
    const panels = queryRefresher(query)
    function invalidate(...parts: string[]) {
      const queryKey = [...m2Key(user), ...parts]
      if (parts[0] === 'sidebar' || parts[0] === 'triggers') {
        for (const entry of query.getQueryCache().findAll({ queryKey })) void panels.request(entry.queryKey)
        return
      }
      void query.invalidateQueries({ queryKey })
    }

    const client = connectEvents({
      status(state) {
        setConnection(state)
        if (state !== 'live') setPresence({})
      },
      presence(channel, snapshot) {
        setPresence((old) => ({ ...old, [channel.slice('conversation:'.length)]: snapshot }))
      },
      revoke(channel) {
        if (channel.startsWith('sidebar:')) {
          query.removeQueries({ queryKey: [...m2Key(user), 'sidebar', channel.slice(8)] })
          query.removeQueries({ queryKey: [...m2Key(user), 'triggers'] })
          invalidate('bots')
          return
        }
        setPresence({})
        if (channel === 'notifications') {
          query.removeQueries({ queryKey: [...m2Key(user), 'inbox'] })
          invalidate('inbox')
          return
        }
        if (!channel.startsWith('conversation:')) return
        const id = channel.slice('conversation:'.length)
        history.forget(id)
        for (const name of ['messages', 'summaries', 'conversation']) {
          query.removeQueries({ queryKey: [...m2Key(user), name, id] })
        }
        discardDraft(id)
        invalidate('conversations')
        invalidate('tasks')
        void navigate({ to: '/', replace: true })
      },
      refresh(channel) {
        if (channel.startsWith('sidebar:')) {
          invalidate('sidebar', channel.slice(8))
          invalidate('triggers')
        }
        if (channel === 'notifications') invalidate('inbox')
        if (channel === 'user') {
          for (const name of ['conversations', 'bots', 'tasks', 'runs', 'providers', 'models', 'memory', 'panel-data', 'sidebar', 'triggers', ...usage]) invalidate(name)
        } else if (channel.startsWith('conversation:')) {
          const id = channel.slice('conversation:'.length)
          void history.request(id)
          invalidate('summaries', id)
          invalidate('conversation', id)
        }
      },
      event(frame) {
        if (frame.channel.startsWith('sidebar:')) {
          invalidate('sidebar', frame.channel.slice(8))
          if (frame.type.startsWith('trigger.')) invalidate('triggers')
          return
        }
        if (frame.channel === 'notifications') {
          invalidate('inbox')
          return
        }
        if (frame.channel === 'user') {
          publish(frame)
          if (/^(message\.(created|updated|completed|answered)|conversation\.|record\.|library\.|device\.|usage\.)/.test(frame.type)) invalidate('sidebar')
          if (frame.type.startsWith('task.') || frame.type.startsWith('run.')) {
            invalidate('tasks')
            invalidate('runs')
          } else if (frame.type.startsWith('memory.') || frame.type.startsWith('episode.')) {
            invalidate('memory')
          } else if (frame.type.startsWith('bot.')) {
            invalidate('bots')
            if (typeof frame.payload.bot_id === 'string') invalidate('bot', frame.payload.bot_id)
          } else if (frame.type === 'message.created' || frame.type.startsWith('conversation.')) {
            invalidate('conversations')
          } else if (frame.type.startsWith('provider.') || frame.type.startsWith('usage.')) {
            for (const name of ['providers', 'models', ...usage]) invalidate(name)
          }
          return
        }
        const id = frame.channel.slice('conversation:'.length)
        if (frame.type === 'message.delta') {
          void history.delta(id, frame)
        } else if (frame.type.startsWith('message.')) {
          void history.request(id)
        } else if (frame.type === 'summary.created') {
          invalidate('summaries', id)
        } else if (frame.type.startsWith('conversation.')) {
          invalidate('conversation', id)
        }
      },
    })
    events.current = client
    return () => {
      for (const entry of activity.current.values()) window.clearTimeout(entry.expiry)
      activity.current.clear()
      events.current = null
      history.close()
      panels.close()
      client.close()
    }
  }, [discardDraft, navigate, publish, query, user])

  useEffect(() => {
    const ids = new Set(watched)
    events.current?.setChannels(['user', ...(inbox ? ['notifications'] : []), ...Array.from(new Set(watchedBots), (id) => 'sidebar:' + id), ...Array.from(ids, (id) => 'conversation:' + id)])
    setPresence((old) => Object.fromEntries(Object.entries(old).filter(([id]) => ids.has(id))))
    for (const [id, state] of activity.current) {
      if (!ids.has(id)) { window.clearTimeout(state.expiry); activity.current.delete(id) }
    }
    if (!inbox || !ids.size) return
    function beat() {
      for (const id of ids) {
        const active = activity.current.get(id)
        events.current?.heartbeat('conversation:' + id, active ? 'typing' : 'reading', active?.cursor)
      }
    }
    const interval = window.setInterval(beat, 10_000)
    return () => window.clearInterval(interval)
  }, [inbox, user, watched, watchedBots])

  useEffect(() => {
    if (!inbox || connection !== 'live') return
    for (const id of new Set(watched)) {
      const active = activity.current.get(id)
      events.current?.heartbeat('conversation:' + id, active ? 'typing' : 'reading', active?.cursor)
    }
  }, [inbox, connection, watched])

  function typing(id: string, cursor: number) {
    if (!inbox) return
    const prior = activity.current.get(id)
    window.clearTimeout(prior?.expiry)
    events.current?.heartbeat('conversation:' + id, 'typing', cursor)
    const expiry = window.setTimeout(() => {
      activity.current.delete(id)
      events.current?.heartbeat('conversation:' + id, 'reading')
    }, 3500)
    activity.current.set(id, { cursor, expiry })
  }
  return { connection, presence, typing }
}
