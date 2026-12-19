import { group, split } from '../layouts/tree'
import type { Tree } from '../layouts/tree'
import { studioPresets } from './presets'
import type { Saved } from '../layouts/data'

export const choices = ['research', 'daily', 'learning', 'focus'] as const
export type Choice = (typeof choices)[number]

export function starterLayout(choice: Choice): Tree {
  if (choice === 'learning') return split('row', group('overview', 'experiments'), group('records'), 50)
  if (choice === 'research') {
    return split('row', group('library'), split('column', group('experiments'), group('documents'), 53), 56)
  }
  if (choice === 'daily') return split('row', group('records'), split('column', group('tasks'), group('documents'), 45), 55)
  return group('overview')
}

export function starterSpace(tree?: Tree) {
  // Legacy daily layouts used the same panels in two columns.
  if (!tree) return
  const key = (value: Tree): string => value.type === 'group'
    ? value.tabs.join(',') : value.dir + '(' + value.children.map(key).join('|') + ')'
  const shape = key(tree)
  for (const space of ['research', 'learning', 'daily'] as const) {
    if ([true, false].some(memory => studioPresets(space, memory, false).some(item => key(item.tree) === shape))) return space
  }
  if (shape === key(starterLayout('learning'))) return 'learning'
  if (shape === key(starterLayout('research'))) return 'research'
  if (shape === key(starterLayout('daily')) || shape === 'row(tasks|documents,records)') return 'daily'
}

export function starterName(base: string, saved: Saved[]) {
  const used = new Set(saved.map(row => row.name.normalize('NFKC').trim().toLowerCase()))
  let name = base
  for (let n = 2; used.has(name.normalize('NFKC').toLowerCase()); n++) name = base + ' ' + n
  return name
}

export function needsWelcome(user: string, empty: boolean, layouts: Saved[]) {
  if (!empty || layouts.length) return false
  try { return localStorage.getItem('mantle:welcome:v1:' + user) !== 'done' } catch { return true }
}

export function finishWelcome(user: string) {
  try { localStorage.setItem('mantle:welcome:v1:' + user, 'done') } catch { /* The live URL still works. */ }
}
