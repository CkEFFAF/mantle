import { useRouterState } from '@tanstack/react-router'
import { useEffect, useState } from 'react'

export type Section = 'defaults' | 'agents' | 'models' | 'bots' | 'memory' | 'library' | 'connectors' | 'channels'
  | 'devices' | 'usage' | 'security' | 'admin' | 'preferences' | 'automation'

export type Destination = {
  view: Section
  space?: 'research' | 'learning' | 'daily'
  service?: 'providers' | 'models' | 'usage'
  scope?: string
  bot?: string
}

// Settings belong to the browser workspace, never to a saved layout or a handoff packet.
export function useSettingsTab() {
  const href = useRouterState({ select: state => state.location.href })
  const [tab, set] = useState<{ page: Destination; active: boolean; origin: string }>()
  useEffect(() => {
    if (tab && tab.origin !== href) set(undefined)
  }, [href, tab])
  function open(to?: Destination) {
    const page = to?.service === 'usage' ? { view: 'usage' as const } : to ?? tab?.page ?? { view: 'agents' }
    set({ page, active: true, origin: href })
  }
  function leave() {
    set(current => current && { ...current, active: false })
  }
  return { page: tab?.page, active: !!tab?.active, open, leave, close: () => set(undefined) }
}
