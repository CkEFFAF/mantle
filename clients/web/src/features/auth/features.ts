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

// Only named, local destinations may cross sign-in. Never retain a user, project, or arbitrary URL.
export function loginDestination(value: unknown) {
  if (value === 'learning' || value === 'research' || value === 'daily' || value === 'welcome'
    || value === 'channels' || value === 'connectors') return value
}

export function isWorkbenchPath(path: string) {
  return /^\/(?:workspace|library|inbox|approvals|automations(?:\/triggers\/[^/]+|\/workflows(?:\/[^/]+)?)?|actions|templates|(?:files|p|d)\/[^/]+|experiments(?:\/(?:compare\/)?[^/]+)?)\/?$/.test(path)
    || path === '/' || path === '/tasks' || path === '/usage' || /^\/(?:memory(?:\/review)?|imports(?:\/[^/]+)?)\/?$/.test(path)
    || /^\/(?:c\/[^/]+|bots\/(?:new|[^/]+\/settings)|settings\/(?:providers|models))\/?$/.test(path)
}
