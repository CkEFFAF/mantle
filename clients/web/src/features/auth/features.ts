import { queryOptions } from '@tanstack/react-query'
import { api } from '../../api/client'
import { responseData } from '../../api/result'

export const workspaceFeatures = queryOptions({
  queryKey: ['features'],
  queryFn: async ({ signal }) => {
    const result = await api.GET('/v1/features', { signal })
    return result.response.status === 404 ? { workspace: false, memory: false, layouts: false, approvals: false, network: false, library_transfers: false } : responseData(result)
  },
  staleTime: 60_000,
  retry: false,
})

export function isWorkbenchPath(path: string) {
  return /^\/(?:workspace|library|inbox(?:\/channels)?|approvals|automations(?:\/triggers\/[^/]+|\/workflows(?:\/[^/]+)?)?|actions|templates|(?:files|p|d)\/[^/]+|experiments(?:\/(?:compare\/)?[^/]+)?)\/?$/.test(path)
    || path === '/' || path === '/tasks' || path === '/usage' || /^\/(?:memory(?:\/review)?|imports(?:\/[^/]+)?)\/?$/.test(path)
    || /^\/(?:c\/[^/]+|bots\/(?:new|[^/]+\/settings)|settings\/(?:providers|models))\/?$/.test(path)
}
