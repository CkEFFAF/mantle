import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { useRef } from 'react'
import { v7 as uuid } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { RecordRow } from '../../panels/contract'
import { useAction } from '../../ui/use-action'
import { useViewer } from '../auth/viewer'

type Body = RecordRow['body']

// The server enforces scope access and version checks. Keep records from
// other tools and other project branches out of each collection.
export function useItems(application: string, project?: string, enabled = true) {
  const { profile } = useViewer()
  const user = profile.user_id
  const scope = project || 'user:' + user
  const queryKey = ['viewer', user, 'surface-items', scope, application]
  const client = useQueryClient()
  const action = useAction()
  const attempt = useRef<{ signature: string; key: string } | null>(null)
  const query = useInfiniteQuery({
    queryKey, enabled, initialPageParam: undefined as string | undefined,
    queryFn: async ({ signal, pageParam }) => responseData(await api.POST('/v1/records/query', {
      signal, body: { types: ['item'], scope, descendants: false, limit: 50, cursor: pageParam,
        where: [{ path: ['application'], op: 'eq', value: application }] },
    })),
    getNextPageParam: page => page.next_cursor ?? undefined,
    // Multiple panes observe the same defaults. A failed read must not remount
    // the desk and start an endless retry on every new observer.
    staleTime: 15000, retry: false, retryOnMount: !application.startsWith('org.mantle.defaults.'),
  })
  const rows = (query.data?.pages.flatMap(page => page.items) ?? []).filter(row =>
    row.type === 'item' && row.scope_id === scope && row.body.application === application &&
    (project || (row.owner_kind === 'user' && row.owner_id === user)))
  async function refresh() { await client.invalidateQueries({ queryKey }) }
  function save(values: Body, row?: RecordRow, done?: (next: RecordRow) => void) {
    return action.action(async () => {
      const body = { ...values, application }
      const signature = JSON.stringify([scope, row?.id, row?.version, body])
      if (signature !== attempt.current?.signature) attempt.current = { signature, key: uuid() }
      const headers = { 'Idempotency-Key': attempt.current.key }
      const next = row ? responseData(await api.PATCH('/v1/records/{record_id}', {
        headers, params: { path: { record_id: row.id } }, body: { version: row.version, body },
      })) : responseData(await api.POST('/v1/records', { headers, body: { type: 'item', scope, body } }))
      attempt.current = null
      await refresh()
      done?.(next)
    })
  }
  function remove(row: RecordRow) {
    return action.action(async () => {
      requireOk(await api.DELETE('/v1/records/{record_id}', { params: { path: { record_id: row.id } } }))
      await refresh()
    })
  }
  return { query, rows, action, save, remove }
}

export function useDefaults(space?: string) {
  const applicable = !!space && space !== 'home'
  const items = useItems('org.mantle.defaults.' + space, undefined, applicable)
  const record = items.rows[0]
  const layout = record?.body.layout
  const speaker = record?.body.speaker
  return { ...items, record, waiting: applicable && items.query.isLoading && !items.query.isFetched,
    layout: typeof layout === 'number' && Number.isSafeInteger(layout) ? layout : undefined,
    speaker: typeof speaker === 'string' ? speaker : undefined }
}
