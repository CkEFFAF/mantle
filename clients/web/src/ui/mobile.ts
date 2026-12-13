import { useSyncExternalStore } from 'react'

const query = '(max-width: 680px)'

function onResize(notify: () => void) {
  const mobile = window.matchMedia(query)
  mobile.addEventListener('change', notify)
  return () => mobile.removeEventListener('change', notify)
}

export const isMobile = () => window.matchMedia(query).matches

export function useMobile() {
  return useSyncExternalStore(onResize, isMobile)
}
