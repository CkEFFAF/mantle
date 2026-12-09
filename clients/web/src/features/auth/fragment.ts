import { useEffect, useState } from 'react'

export function useFragmentValue(name: string): string {
  const [value] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get(name) ?? '')
  useEffect(() => {
    if (value !== '') {
      const { pathname, search } = window.location
      window.history.replaceState(window.history.state, '', pathname + search)
    }
  }, [value])
  return value
}
