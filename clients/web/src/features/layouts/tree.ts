import { panelRegistry } from '../../panels/registry'

export type Group = { type: 'group'; tabs: string[]; active: string }
export type Split = { type: 'split'; dir: 'row' | 'column'; sizes: [number, number]; children: [Tree, Tree] }
export type Tree = Group | Split
export type Edge = 'center' | 'left' | 'right' | 'top' | 'bottom'
export type Placement = 'side' | 'bottom' | 'floating' | 'hidden'

export const group = (first: string, ...tabs: string[]): Group => ({ type: 'group', tabs: [first, ...tabs], active: first })
export const split = (dir: Split['dir'], a: Tree, b: Tree, size = 50): Split =>
  ({ type: 'split', dir, children: [a, b], sizes: [size, 100 - size] })

export function groups(tree: Tree | null): Group[] {
  return !tree ? [] : tree.type === 'group' ? [tree] : tree.children.flatMap(groups)
}

export const firstGroup = (tree: Tree): Group => tree.type === 'group' ? tree : firstGroup(tree.children[0])
export const tabs = (tree: Tree | null) => groups(tree).flatMap((item) => item.tabs)
export const containing = (tree: Tree | null, id: string) => groups(tree).find((item) => item.tabs.includes(id))

// Both server responses and per-browser resume data must satisfy the same bounds.
export function isTree(value: unknown): value is Tree {
  const seen = new Set<string>()
  let count = 0
  function valid(item: unknown, depth: number): boolean {
    if (!item || typeof item !== 'object' || depth > 5) return false
    const node = item as Record<string, unknown>
    if (node.type === 'split') {
      return Object.keys(node).length === 4 && (node.dir === 'row' || node.dir === 'column')
        && Array.isArray(node.sizes) && node.sizes.length === 2 && node.sizes.every(Number.isInteger)
        && node.sizes[0] >= 10 && node.sizes[0] <= 90 && node.sizes[0] + node.sizes[1] === 100
        && Array.isArray(node.children) && node.children.length === 2
        && node.children.every((child) => valid(child, depth + 1))
    }
    return node.type === 'group' && Object.keys(node).length === 3 && ++count <= 6
      && Array.isArray(node.tabs) && node.tabs.length <= 24 && node.tabs.includes(node.active)
      && node.tabs.every((id: unknown) => {
        if (typeof id !== 'string' || !panelRegistry.resolve(id) || seen.has(id) || seen.size >= 24) return false
        seen.add(id)
        return true
      })
  }
  return valid(value, 0)
}

function replace(tree: Tree, target: Tree, result: Tree | null): Tree | null {
  if (tree === target) return result
  if (tree.type === 'group') return tree
  const [a, b] = tree.children
  const left = replace(a, target, result)
  const right = replace(b, target, result)
  if (!left || !right) return left ?? right
  return left === a && right === b ? tree : { ...tree, children: [left, right] }
}

export function resize(tree: Tree, target: Split, percent: number): Tree {
  const size = Math.max(10, Math.min(90, Math.round(percent)))
  return replace(tree, target, { ...target, sizes: [size, 100 - size] }) ?? tree
}

export function close(tree: Tree, id: string): Tree | null {
  const target = containing(tree, id)
  if (!target) return tree
  const rest = target.tabs.filter((tab) => tab !== id)
  const active = target.active !== id ? target.active : rest[Math.min(target.tabs.indexOf(id), rest.length - 1)]
  return replace(tree, target, active ? { ...target, tabs: rest, active } : null)
}

export function activate(tree: Tree | null, id: string, anchor?: string): Tree {
  if (!tree) return group(id)
  const opened = containing(tree, id)
  const target = opened ?? containing(tree, anchor ?? '') ?? firstGroup(tree)
  const result = replace(tree, target, { type: 'group', active: id, tabs: opened ? target.tabs : [...target.tabs, id] })
  return isTree(result) ? result : tree
}

// An adjacent leaf can disappear when its only tab moves. Resolve the destination again
// using a surviving tab rather than an index into the old split tree.
export function move(tree: Tree, id: string, anchor: string, edge: Edge): Tree {
  const target = containing(tree, anchor)
  if (!target || !containing(tree, id)) return tree
  if (edge === 'center' && anchor === id) return activate(tree, id)
  const survivor = id === anchor ? target.tabs.find((tab) => tab !== id) : anchor
  const rest = close(tree, id)
  if (!rest || !survivor) return tree
  const destination = containing(rest, survivor)
  if (!destination) return tree
  let next: Tree
  if (edge === 'center') {
    const items = [...destination.tabs]
    items.splice(items.indexOf(survivor), 0, id)
    next = { type: 'group', tabs: items, active: id }
  } else {
    const dir = edge === 'top' || edge === 'bottom' ? 'column' : 'row'
    next = edge === 'left' || edge === 'top' ? split(dir, group(id), destination) : split(dir, destination, group(id))
  }
  const result = replace(rest, destination, next)
  return isTree(result) ? result : tree
}

export function dropZone(x: number, y: number): Edge {
  const side = Math.min(x, 1 - x)
  const end = Math.min(y, 1 - y)
  if (end <= 0.2 && end < side) return y < 0.5 ? 'top' : 'bottom'
  if (side <= 0.4) return x < 0.5 ? 'left' : 'right'
  return 'center'
}

export function minimumWidth(tree: Tree): number {
  if (tree.type === 'group') return 360
  const a = minimumWidth(tree.children[0])
  const b = minimumWidth(tree.children[1])
  return tree.dir === 'row' ? a + 6 + b : Math.max(a, b)
}

const paneHeight = 190
const dividerSize = 6

function minimumHeight(tree: Tree): number {
  if (tree.type === 'group') return paneHeight
  const a = minimumHeight(tree.children[0])
  const b = minimumHeight(tree.children[1])
  return tree.dir === 'column' ? a + dividerSize + b : Math.max(a, b)
}

// Use the same limits for drag, keyboard and automatic fitting. A nested split
// can fold independently when the entire saved layout no longer fits.
export function splitRange(tree: Split, length: number): [number, number] {
  const row = tree.dir === 'row'
  const min = row ? minimumWidth : minimumHeight
  const room = length - dividerSize
  const base = row ? 360 : paneHeight
  if (room < base * 2) return [50, 50]
  const [a, b] = tree.children
  const fits = length >= min(tree)
  return [Math.max(10, (fits ? min(a) : base) * 100 / room), Math.min(90, 100 - (fits ? min(b) : base) * 100 / room)]
}

export function fit(tree: Tree, width: number, focus: string, mobile = false, height = Infinity): Tree {
  if (tree.type === 'group') return tree
  const [a, b] = tree.children
  const row = tree.dir === 'row'
  const length = row ? width : height
  if (mobile || length < (row ? 720 : 2 * paneHeight) + dividerSize) {
    const items = tabs(tree)
    return { type: 'group', tabs: items, active: items.includes(focus) ? focus : firstGroup(tree).active }
  }
  const [lo, hi] = splitRange(tree, length)
  const size = Math.min(hi, Math.max(lo, tree.sizes[0]))
  const room = length - dividerSize
  const leading = room * size / 100
  const trailing = room * (100 - size) / 100
  const first = fit(a, row ? leading : width, focus, false, row ? height : leading)
  const second = fit(b, row ? trailing : width, focus, false, row ? height : trailing)
  if (size !== tree.sizes[0]) return { ...tree, sizes: [size, 100 - size], children: [first, second] }
  return first === a && second === b ? tree : { ...tree, children: [first, second] }
}

export function preset(roles: string[], chat: string | undefined, memory: boolean): Tree {
  const lab = roles.some((role) => /^(lab|experiment[ _-]?runner)$/i.test(role))
  const reading = memory && roles.some((role) => /^(research|writing)$/i.test(role))
  const main = lab ? group('experiments') : reading ? group('memory', 'overview') : group('overview')
  if (!chat && !lab && !reading) {
    return split('row', main, split('column', group('tasks', 'devices'), group('usage', 'library'), 52), 57)
  }
  const extra = lab ? group('devices', 'tasks') : group('tasks', 'usage')
  return split('row', main, chat ? split('column', extra, group(chat), 44) : extra, 58)
}
