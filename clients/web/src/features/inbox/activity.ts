import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api } from '../../api/client'
import { m2Key } from '../workbench/queries'

export function useInboxActivity(enabled: boolean, user: string, zone?: string | null) {
  const cache = useQueryClient()
  useEffect(() => {
    if (!enabled) return
    let last = 0
    const abort = new AbortController()
    function active() {
      if (document.visibilityState !== 'visible' || Date.now() - last < 180_000) return
      last = Date.now()
      void api.POST('/v1/notification-channels/activity', {
        body: { zone: zone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC', hour: 8, away_hours: 6 },
        signal: abort.signal,
      }).then(({ data }) => {
        if (data && !abort.signal.aborted) return cache.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
      }).catch(() => { /* Offline or signing out. Retry on the next interaction. */ })
    }
    active()
    for (const event of ['focus', 'pointerdown', 'keydown', 'visibilitychange']) {
      window.addEventListener(event, active, { signal: abort.signal })
    }
    return () => abort.abort()
  }, [enabled, user, zone, cache])
}
