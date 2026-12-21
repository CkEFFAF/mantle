import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'

export type Bot = components['schemas']['BotReply']
export type Conversation = components['schemas']['ConversationReply']
export type ChatMessage = components['schemas']['MessageReply']
export type Task = components['schemas']['mantle__gateway__routes__tasks__TaskReply']
export type TaskStatus = Task['status']

const MESSAGE_PAGE = 40
export const m2Key = (user: string) => ['viewer', user, 'm2'] as const
export const messageKey = (user: string, id: string) => [...m2Key(user), 'messages', id] as const

export const botsQuery = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'bots'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/bots', { signal })),
})

export const conversationList = (user: string) => queryOptions({
  queryKey: [...m2Key(user), 'conversations'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/conversations', {
    signal, params: { query: { limit: 80 } },
  })),
})

export const conversationQuery = (user: string, id: string) => queryOptions({
  queryKey: [...m2Key(user), 'conversation', id],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/conversations/{conversation_id}', {
    signal, params: { path: { conversation_id: id } },
  })),
})

export const messagesQuery = (user: string, id: string) => infiniteQueryOptions({
  queryKey: messageKey(user, id),
  initialPageParam: null as string | null,
  queryFn: async ({ signal, pageParam }) => responseData(await api.GET('/v1/conversations/{conversation_id}/messages', {
    signal, params: { path: { conversation_id: id }, query: { limit: MESSAGE_PAGE, before: pageParam ?? undefined } },
  })),
  getNextPageParam: (oldest) => oldest.length === MESSAGE_PAGE ? oldest[0]?.id : undefined,
})

export const summariesQuery = (user: string, id: string) => queryOptions({
  queryKey: [...m2Key(user), 'summaries', id],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/conversations/{conversation_id}/summaries', {
    signal, params: { path: { conversation_id: id }, query: { limit: 1 } },
  })),
})

export type TaskFilter = { scope?: string; bot?: string; status?: TaskStatus; conversation?: string; limit?: number }

export const tasksQuery = (user: string, filter: TaskFilter = {}) =>
  queryOptions({
    queryKey: [...m2Key(user), 'tasks', filter],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/tasks', {
      signal, params: { query: { ...filter, limit: filter.limit ?? 100 } },
    })),
  })

export const runsQuery = (user: string, task: string) => queryOptions({
  queryKey: [...m2Key(user), 'runs', task],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/tasks/{task_id}/runs', {
    signal, params: { path: { task_id: task } },
  })),
})

export function projectOptions(user: string) {
  return queryOptions({
    queryKey: [...m2Key(user), 'projects'],
    queryFn: async ({ signal }) => {
      const all: components['schemas']['ScopeReply'][] = []
      const root = 'user:' + user
      const parents = new Set([root])
      // Only the roots endpoint creates the personal scope for a new account.
      responseData(await api.GET('/v1/scopes', { signal }))
      for (const parent of parents) {
        let cursor: string | undefined
        do {
          const page: components['schemas']['ScopePage'] = responseData(await api.GET('/v1/scopes', {
            signal, params: { query: { parent, cursor, limit: 100 } },
          }))
          for (const scope of page.items) {
            if (scope.status !== 'active') continue
            if (scope.kind === 'project') all.push(scope)
            if (scope.kind === 'domain' && scope.id.startsWith(root + '/')) parents.add(scope.id)
          }
          cursor = page.next_cursor ?? undefined
        } while (cursor)
      }
      return all
    },
  })
}
