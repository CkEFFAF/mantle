import { createContext } from 'react'

type Listener = { refresh: () => void; revoke: () => void }

// One workbench connection, even when several file panels are open.
export function createTransferFeed(watch: (active: boolean) => void) {
  const listeners = new Set<Listener>()
  return {
    subscribe(listener: Listener) {
      listeners.add(listener)
      watch(true)
      return () => {
        listeners.delete(listener)
        if (!listeners.size) watch(false)
      }
    },
    refresh() { for (const listener of listeners) listener.refresh() },
    revoke() { for (const listener of listeners) listener.revoke() },
  }
}

export const TransferFeed = createContext<ReturnType<typeof createTransferFeed> | null>(null)
