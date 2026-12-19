import { useCallback, useMemo, useSyncExternalStore } from 'react'

const query = '(max-width: 680px)'

export function useNarrow(limit: number) {
  const media = useMemo(() => window.matchMedia('(max-width: ' + limit + 'px)'), [limit])
  const subscribe = useCallback((notify: () => void) => {
    media.addEventListener('change', notify)
    return () => media.removeEventListener('change', notify)
  }, [media])
  return useSyncExternalStore(subscribe, () => media.matches)
}

export const isMobile = () => window.matchMedia(query).matches

export function useMobile() {
  return useNarrow(680)
}
