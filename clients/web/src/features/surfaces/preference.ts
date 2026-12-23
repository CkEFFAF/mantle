export const preferenceKey = (user: string) => 'mantle:surfaces:v2:' + user

export function prefersLive(user: string) {
  try { return localStorage.getItem(preferenceKey(user)) === 'live' } catch { return false }
}

export function rememberLive(user: string) {
  try { localStorage.setItem(preferenceKey(user), 'live') } catch { /* The URL still selects the live board. */ }
}

export type Surface = 'research' | 'daily' | 'learning' | 'home'
const lastKey = (user: string) => 'mantle:active-workspace:v1:' + user

export function rememberSurface(user: string, space?: Surface, scope?: string, layout?: string) {
  try {
    if (space) localStorage.setItem(lastKey(user), JSON.stringify({ space, scope, layout }))
    else localStorage.removeItem(lastKey(user))
  } catch { /* Storage may be disabled. */ }
}

export function lastSurface(user: string, projects: { id: string }[]): { space?: Surface; scope?: string; layout?: string } {
  try {
    const saved = JSON.parse(localStorage.getItem(lastKey(user)) || '{}') as { space?: unknown; scope?: unknown; layout?: unknown }
    const layout = typeof saved.layout === 'string' && surfaceKind(user, saved.layout) === saved.space ? saved.layout : undefined
    if (saved.space === 'research') return { space: 'research', layout, scope: projects.find(p => p.id === saved.scope)?.id }
    if (saved.space === 'daily' || saved.space === 'learning' || saved.space === 'home') return { space: saved.space, layout }
  } catch { /* Bad preferences must not prevent sign-in. */ }
  return {}
}

// Only the server layout ID and template are pinned locally. Titles and content stay on the server.
const surfaceKey = (user: string, id: string) => 'mantle:surface-template:v1:' + user + ':' + id
export function surfaceKind(user: string, id: string): Surface | undefined {
  try {
    const value = localStorage.getItem(surfaceKey(user, id))
    if (value === 'research' || value === 'daily' || value === 'learning' || value === 'home') return value
  } catch { /* The saved layout remains available in the switcher. */ }
}

export function pinSurface(user: string, id: string, space?: Surface) {
  try {
    if (space) localStorage.setItem(surfaceKey(user, id), space)
    else localStorage.removeItem(surfaceKey(user, id))
  } catch { /* Browsers can disable local persistence. */ }
}
