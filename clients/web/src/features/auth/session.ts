import { queryOptions } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, setCsrf } from '../../api/client'

export const authConfig = queryOptions({
  queryKey: ['auth', 'config'],
  queryFn: async ({ signal }) => {
    const result = await api.GET('/v1/auth/config', { signal })
    if (result.data === undefined) throw result.error ?? new Error('Configuration unavailable')
    return result.data
  },
  staleTime: 30_000,
  retry: false,
})

export const browserSession = queryOptions({
  queryKey: ['auth', 'session'],
  queryFn: async ({ signal }) => {
    const result = await api.GET('/v1/auth/session', { signal })
    signal.throwIfAborted()
    if (result.response.status === 401) {
      setCsrf(null)
      return null
    }
    if (result.data === undefined) throw result.error ?? new Error('Session unavailable')
    setCsrf(result.data.csrf_token, result.data.user_id)
    return { id: result.data.user_id, pending: result.data.mfa_pending }
  },
  staleTime: 15_000,
  refetchOnWindowFocus: false,
  retry: false,
})

// Step-up replaces the browser cookie while a WebSocket still carries the old session.
export async function recheckSession(query: QueryClient, userId: string) {
  try {
    const current = await query.fetchQuery({ ...browserSession, staleTime: 0 })
    return current?.id === userId && !current.pending
  } catch {
    return false
  }
}
