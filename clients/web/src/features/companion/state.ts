import { useEffect, useState } from 'react'
import { characters } from './animal'
import type { Character } from './animal'

export type Point = { x: number; y: number }
export const shortcuts = ['ask', 'focus', 'approvals', 'notifications', 'task', 'note', 'inspect', 'agent', 'import', 'review', 'bot'] as const
export type Shortcut = (typeof shortcuts)[number]
export type Destination = Shortcut | 'shortcuts'

export function ordered(value: unknown): Shortcut[] {
  const chosen = new Set<Shortcut>()
  if (Array.isArray(value)) for (const key of value) {
    if (shortcuts.includes(key)) chosen.add(key)
  }
  return [...new Set([...chosen, ...shortcuts])]
}

export function reorder(items: Shortcut[], key: Shortcut, index: number) {
  const rest = items.filter(item => item !== key)
  rest.splice(Math.max(0, Math.min(index, rest.length)), 0, key)
  return rest
}

type Preferences = {
  order?: Shortcut[]
  remaining?: number
  hidden: boolean
  quiet: boolean
  character?: Character
  slow?: boolean
  desktop?: Point
  phone?: Point
  focusUntil?: number
  focusMinutes?: number
}

function point(input: unknown) {
  if (!input || typeof input !== 'object' || !('x' in input) || !('y' in input)) return
  const { x, y } = input
  if (typeof x === 'number' && typeof y === 'number' && x >= 0 && x <= 1 && y >= 0 && y <= 1) return { x, y }
}

export function readPreferences(key: string): Preferences {
  try {
    const value = JSON.parse(localStorage.getItem(key) ?? '{}')
    return {
      order: ordered(value.order),
      remaining: Number.isSafeInteger(value.remaining) && value.remaining > 0 && value.remaining <= 180 * 60000
        && !value.focusUntil ? value.remaining : undefined,
      hidden: value.hidden === true, quiet: value.quiet === true,
      slow: value.slow === true,
      character: characters.find(kind => kind === value.character),
      desktop: point(value.desktop), phone: point(value.phone),
      focusMinutes: Number.isInteger(value.focusMinutes) && value.focusMinutes > 0 && value.focusMinutes <= 180
        ? value.focusMinutes : undefined,
      focusUntil: typeof value.focusUntil === 'number' && Number.isFinite(value.focusUntil) ? value.focusUntil : undefined,
    }
  } catch { return { hidden: false, quiet: false } }
}

export function useCompanion(user: string) {
  const key = 'mantle:companion:v1:' + user
  const [prefs, set] = useState(() => readPreferences(key))
  const [target, panel] = useState<{ bot?: string; destination?: Destination; draft?: string }>()
  useEffect(() => {
    try { localStorage.setItem(key, JSON.stringify(prefs)) } catch { /* Preferences can stay in memory. */ }
  }, [key, prefs])
  function update(changes: Partial<Preferences>) { set(current => ({ ...current, ...changes })) }
  function open(bot?: string, destination?: Destination, draft?: string) {
    if (prefs.hidden) update({ hidden: false })
    panel({ bot, destination, draft })
  }
  function close() { panel(undefined) }
  function toggle() { close(); update({ hidden: !prefs.hidden }) }
  function start() { update({ focusUntil: Date.now() + (prefs.focusMinutes ?? 25) * 60000, remaining: undefined }) }
  function stop() { update({ focusUntil: undefined, remaining: undefined }) }
  function pause() {
    const now = Date.now()
    if (prefs.remaining) update({ focusUntil: now + prefs.remaining, remaining: undefined })
    else if (prefs.focusUntil && prefs.focusUntil > now) update({ remaining: prefs.focusUntil - now, focusUntil: undefined })
  }
  return { prefs, update, target, open, close, toggle, start, stop, pause }
}

export type Bounds = { width: number; height: number; size: number; minY: number; maxY: number; maxX: number }
const pad = 8
const clamp = (n: number, min: number, max: number) => Math.min(max, Math.max(min, n))

export function limits(width: number, height: number, mobile: boolean, bottom = 0): Bounds {
  const size = Math.min(mobile ? 68 : 90, Math.max(1, Math.min(width, height) - pad * 2))
  const minY = Math.max(pad, Math.min(54, height - size - pad))
  return { width, height, size, minY, maxX: Math.max(pad, width - size - pad),
    maxY: Math.max(minY, height - size - bottom - (mobile ? 16 : 20)) }
}

export function contain({ x, y }: Point, box: Bounds): Point {
  return { x: clamp(x, pad, box.maxX), y: clamp(y, box.minY, box.maxY) }
}

export function remember(p: Point, box: Bounds): Point {
  const { x, y } = contain(p, box)
  return { x: (x - pad) / Math.max(1, box.maxX - pad), y: (y - box.minY) / Math.max(1, box.maxY - box.minY) }
}

export function position(ratio: Point | undefined, box: Bounds, inset: number, mobile: boolean) {
  if (ratio) return contain({ x: pad + ratio.x * (box.maxX - pad), y: box.minY + ratio.y * (box.maxY - box.minY) }, box)
  return contain({ x: box.width - box.size - inset - (mobile ? 16 : 24), y: box.maxY }, box)
}

export function floatingBox(p: Point, box: Bounds, width: number, height: number) {
  const side = p.x + box.size + 10 + width <= box.width - pad ? p.x + box.size + 10
    : p.x - 10 - width >= pad ? p.x - 10 - width : p.x + (box.size - width) / 2
  const overlap = side < p.x + box.size && side + width > p.x
  const top = overlap ? (p.y >= height + 22 ? p.y - height - 10 : p.y + box.size + 10)
    : p.y + (box.size - height) / 2
  return { left: clamp(side, pad, Math.max(pad, box.width - width - pad)),
    top: clamp(top, pad, Math.max(pad, box.maxY + box.size - height)) }
}

export function countdown(deadline: number, now: number) {
  const seconds = Math.max(0, Math.ceil((deadline - now) / 1000))
  return Math.floor(seconds / 60).toString().padStart(2, '0') + ':' + (seconds % 60).toString().padStart(2, '0')
}
