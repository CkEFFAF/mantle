import { infiniteQueryOptions } from '@tanstack/react-query'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { viewerKey } from '../auth/session'

export type ListedDevice = components['schemas']['DeviceReply'] | components['schemas']['SharedDeviceReply']

export const liveDeviceStatus = { refetchInterval: 5_000, refetchIntervalInBackground: false }

export function deviceListOptions(userId: string) {
  return infiniteQueryOptions({
    queryKey: [...viewerKey(userId), 'devices', 'list'],
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/devices', {
      params: { query: { cursor: pageParam } }, signal,
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    ...liveDeviceStatus,
  })
}

export function listedDeviceStatus(device: ListedDevice) {
  return 'revoked_at' in device && device.revoked_at !== null ? 'revoked' : device.status
}
