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

/** Account pages (devices, network, security, admin). They join the workbench whenever the
 * instance has one, and keep their own simple page otherwise (an M1-only instance, or an
 * account that must set up a second factor first). */
export function isAccountPath(path: string) {
  return /^\/(?:devices(?:\/[^/]+)?|network|settings\/security|admin)\/?$/.test(path)
    && !/^\/devices\/(?:enroll|share)\/?$/.test(path)
}

/** Every page under Settings, which share one row of tabs. */
export function isSettingsPath(path: string) {
  return isAccountPath(path) || /^\/(?:settings\/(?:providers|models)|usage)\/?$/.test(path)
}
