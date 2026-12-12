/** The React adapter for trusted first-party components. */
import { useInfiniteQuery } from '@tanstack/react-query'
import { createContext, use, useEffect, useLayoutEffect, useRef } from 'react'
import { useViewer } from '../features/auth/viewer'
import { authorize, panelKey } from './api'
import type { PanelContext, PanelEvent, PanelModule, PanelProps, Subscription } from './contract'

export const ActivePanel = createContext<PanelContext | null>(null)

export function usePanel() {
  const panel = use(ActivePanel)
  if (!panel) throw new Error('Missing panel host')
  return panel
}

export function usePanelParams() {
  return usePanel().params
}

export function usePanelEvents(onEvent: (event: PanelEvent) => void) {
  const { events } = usePanel()
  useEffect(() => {
    const subscription = events({}, onEvent)
    return () => subscription.unsubscribe()
  }, [events, onEvent])
}

export function useRecords(kind?: string, text?: string) {
  const panel = usePanel()
  const { profile } = useViewer()
  authorize(panel, 'records.read')
  const { api, scope } = panel
  return useInfiniteQuery({
    queryKey: [...panelKey(profile.user_id, scope.id), 'list', kind, text],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ signal, pageParam }) => api.records({ type: kind, text, cursor: pageParam }, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    gcTime: 0, retry: false,
  })
}

export function moduleComponent(module: PanelModule) {
  return function MountedPanel({ panel }: PanelProps) {
    const element = useRef<HTMLDivElement>(null)
    useLayoutEffect(() => {
      if (!element.current) return
      const subscriptions = new Set<Subscription>()
      let dispose: (() => void) | undefined
      let disposed = false
      function release() {
        disposed = true
        try { dispose?.() } finally {
          for (const entry of subscriptions) entry.unsubscribe()
          subscriptions.clear()
        }
      }
      try {
        dispose = module.mount(element.current, {
          ...panel,
          events(filter, receive) {
            if (disposed) throw new Error('Panel unmounted')
            const entry = panel.events(filter, receive)
            subscriptions.add(entry)
            return { unsubscribe() { if (subscriptions.delete(entry)) entry.unsubscribe() } }
          },
        })
      } catch (error) {
        release()
        throw error
      }
      return release
    }, [panel])
    return <div data-module={module.id} ref={element} />
  }
}
