export type Group = { type: 'group'; tabs: string[]; active: string }
export type Split = { type: 'split'; dir: 'row' | 'column'; sizes: [number, number]; children: [Tree, Tree] }
export type Tree = Group | Split
export type Edge = 'center' | 'left' | 'right' | 'top' | 'bottom'
export type Placement = 'side' | 'bottom' | 'floating' | 'hidden'
export const fixedPanels = ['overview', 'tasks', 'experiments', 'memory', 'devices', 'usage'] as const
export type FixedPanel = typeof fixedPanels[number]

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
        if (typeof id !== 'string' || id.length > 41 || seen.has(id) || seen.size >= 24) return false
        seen.add(id)
        return fixedPanels.some((panel) => panel === id)
          || /^chat:[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id)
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

export function fit(tree: Tree, width: number, focus: string, mobile = false): Tree {
  if (tree.type === 'group') return tree
  const [a, b] = tree.children
  const aw = tree.dir === 'row' ? (width - 6) * tree.sizes[0] / 100 : width
  const bw = tree.dir === 'row' ? (width - 6) * tree.sizes[1] / 100 : width
  if (mobile || Math.min(aw, bw) < 360) {
    const items = tabs(tree)
    return { type: 'group', tabs: items, active: items.includes(focus) ? focus : firstGroup(tree).active }
  }
  const first = fit(a, aw, focus)
  const second = fit(b, bw, focus)
  return first === a && second === b ? tree : { ...tree, children: [first, second] }
}

export function preset(roles: string[], chat: string | undefined, memory: boolean): Tree {
  const lab = roles.some((role) => /^(lab|experiment[ _-]?runner)$/i.test(role))
  const reading = memory && roles.some((role) => /^(research|writing)$/i.test(role))
  const main = lab ? group('experiments') : reading ? group('memory', 'overview') : group('overview')
  const extra = lab ? group('devices', 'tasks') : group('tasks', 'usage')
  return split('row', main, chat ? split('column', extra, group(chat), 44) : extra, 58)
}
