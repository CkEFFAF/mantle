import { infiniteQueryOptions } from '@tanstack/react-query'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import { viewerKey } from '../auth/viewer'

export const deviceList = (user: string) => infiniteQueryOptions({
  queryKey: [...viewerKey(user), 'devices', 'list'],
  initialPageParam: undefined as string | undefined,
  queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/devices', {
    params: { query: { cursor: pageParam } }, signal,
  })),
  getNextPageParam: (page) => page.next_cursor ?? undefined,
  refetchIntervalInBackground: false,
})
