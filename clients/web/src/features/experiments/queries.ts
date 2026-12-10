import { infiniteQueryOptions, keepPreviousData, queryOptions } from '@tanstack/react-query'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { m2Key } from '../workbench/queries'

export type Experiment = components['schemas']['ExperimentReply']
export type ExperimentStatus = Experiment['status']
export const statuses = ['running', 'finished', 'failed', 'crashed'] as const satisfies ExperimentStatus[]
const LIVE_MS = 10_000

export const experimentsKey = (user: string) => [...m2Key(user), 'experiments'] as const

export const projectsQuery = (user: string) => queryOptions({
  queryKey: [...experimentsKey(user), 'projects'],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/experiment-projects', { signal })),
})

export const experimentListQuery = (user: string, project: string, status: ExperimentStatus | '') => infiniteQueryOptions({
  queryKey: [...experimentsKey(user), 'list', project, status],
  initialPageParam: '' as string,
  queryFn: async ({ pageParam, signal }) => responseData(await api.GET('/v1/experiments', {
    signal, params: { query: {
      project: project || undefined, status: status || undefined, limit: 200, cursor: pageParam || undefined,
    } },
  })),
  getNextPageParam: (last) => last.next_cursor ?? undefined,
  refetchInterval: (query) => query.state.data?.pages.some(
    (page) => page.items.some((item) => item.status === 'running'),
  ) ? LIVE_MS : false,
})

export const experimentQuery = (user: string, id: string) => queryOptions({
  queryKey: [...experimentsKey(user), 'one', id],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/experiments/{experiment_id}', {
    signal, params: { path: { experiment_id: id } },
  })),
  refetchInterval: (query) => query.state.data?.status === 'running' ? LIVE_MS : false,
})

export const keysQuery = (user: string, id: string, live: boolean) => queryOptions({
  queryKey: [...experimentsKey(user), 'keys', id],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/experiments/{experiment_id}/metrics', {
    signal, params: { path: { experiment_id: id } },
  })),
  refetchInterval: live ? LIVE_MS : false,
})

export const seriesQuery = (user: string, id: string, keys: string[], live: boolean) => queryOptions({
  queryKey: [...experimentsKey(user), 'series', id, keys],
  queryFn: async ({ signal }) => responseData(await api.GET('/v1/experiments/{experiment_id}/series', {
    signal, params: { path: { experiment_id: id }, query: { key: keys, max_points: 1000 } },
  })),
  enabled: keys.length > 0,
  placeholderData: keepPreviousData,
  refetchInterval: live ? LIVE_MS : false,
})

export function duration(start: string, end: string | null, now = Date.now()): string {
  const seconds = Math.max(0, Math.round(((end ? new Date(end).getTime() : now) - new Date(start).getTime()) / 1000))
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (hours > 0) return `${hours}h ${minutes}m`
  if (minutes > 0) return `${minutes}m ${seconds % 60}s`
  return `${seconds}s`
}

/** Summary entries that are plain numbers, the SDK's own bookkeeping left out. */
export function numericSummary(experiment: Experiment): [string, number][] {
  return Object.entries(experiment.summary)
    .filter((entry): entry is [string, number] => typeof entry[1] === 'number' && !entry[0].startsWith('_'))
}
