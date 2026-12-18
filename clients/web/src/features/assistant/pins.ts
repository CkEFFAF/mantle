import { useEffect, useState } from 'react'

// Resource cards pinned to the top bar. A per-browser convenience: losing it only unpins the cards.
const key = (user: string) => 'mantle:xiaomo:pins:' + user
const listeners = new Set<() => void>()

export function readPins(user: string): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key(user)) ?? '[]')
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string').slice(0, 8) : []
  } catch {
    return []
  }
}

export function togglePin(user: string, id: string) {
  const current = readPins(user)
  const next = current.includes(id) ? current.filter((item) => item !== id) : [...current, id]
  try { localStorage.setItem(key(user), JSON.stringify(next)) } catch { /* Storage may be disabled. */ }
  for (const listener of listeners) listener()
}

export function usePins(user: string) {
  const [pins, setPins] = useState(() => readPins(user))
  useEffect(() => {
    const update = () => setPins(readPins(user))
    listeners.add(update)
    addEventListener('storage', update)
    return () => { listeners.delete(update); removeEventListener('storage', update) }
  }, [user])
  return pins
}
