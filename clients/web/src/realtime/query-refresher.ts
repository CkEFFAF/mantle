import { hashKey } from '@tanstack/react-query'
import type { QueryClient, QueryKey } from '@tanstack/react-query'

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
