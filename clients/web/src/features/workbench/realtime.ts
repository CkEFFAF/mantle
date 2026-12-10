import { useQueryClient } from '@tanstack/react-query'
import type { InfiniteData, QueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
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

export function useWorkbenchEvents(user: string, conversationId: string | null, discardDraft: (id: string) => void) {
  const query = useQueryClient()
  const navigate = useNavigate()
  const [connection, setConnection] = useState<Connection>('connecting')
  const events = useRef<ReturnType<typeof connectEvents> | null>(null)

  useEffect(() => {
    const usage = ['usage-totals', 'usage-cards', 'usage-limits']
    function invalidate(...parts: string[]) {
      void query.invalidateQueries({ queryKey: [...m2Key(user), ...parts] })
    }

    const client = connectEvents({
      status: setConnection,
      revoke(channel) {
        if (!channel.startsWith('conversation:')) return
        const id = channel.slice('conversation:'.length)
        for (const name of ['messages', 'summaries', 'conversation']) {
          query.removeQueries({ queryKey: [...m2Key(user), name, id] })
        }
        discardDraft(id)
        invalidate('conversations')
        invalidate('tasks')
        void navigate({ to: '/', replace: true })
      },
      refresh(channel) {
        if (channel === 'user') {
          for (const name of ['conversations', 'bots', 'tasks', 'runs', 'providers', 'models', ...usage]) invalidate(name)
        } else if (channel.startsWith('conversation:')) {
          const id = channel.slice('conversation:'.length)
          invalidate('messages', id)
          invalidate('summaries', id)
          invalidate('conversation', id)
        }
      },
      event(frame) {
        if (frame.channel === 'user') {
          if (frame.type.startsWith('task.') || frame.type.startsWith('run.')) {
            invalidate('tasks')
            invalidate('runs')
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
          if (!applyDelta(query, user, id, frame)) invalidate('messages', id)
        } else if (frame.type.startsWith('message.')) {
          invalidate('messages', id)
        } else if (frame.type === 'summary.created') {
          invalidate('summaries', id)
        } else if (frame.type.startsWith('conversation.')) {
          invalidate('conversation', id)
        }
      },
    })
    events.current = client
    return () => {
      events.current = null
      client.close()
    }
  }, [discardDraft, navigate, query, user])

  useEffect(() => {
    events.current?.setChannels(conversationId ? ['user', `conversation:${conversationId}`] : ['user'])
  }, [user, conversationId])

  return connection
}
