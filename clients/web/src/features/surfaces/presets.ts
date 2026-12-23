import { group, split } from '../layouts/tree'
import type { Tree } from '../layouts/tree'
import type { WorkspaceData } from '../../panels/contract'

type Preset = { name: string; tree: Tree }

// Use registered panel keys so saved layouts and handoffs remain portable.
export function studioPresets(space: WorkspaceData['space'], memory: boolean, zh: boolean): Preset[] {
  const notes = ['documents', 'records', 'overview']
  const queue = memory ? ['devices', 'memory', 'usage'] : ['devices', 'usage']
  if (space === 'research') return [
    { name: zh ? '阅读 + 实验' : 'Reading + experiments', tree: split('row', group('library', ...notes),
      split('column', group('experiments', 'files'), group('tasks', ...queue), 62), 52) },
    { name: zh ? '实验为主' : 'Experiments', tree: split('row', group('experiments', ...notes),
      split('column', group('files', 'devices'), group('tasks', 'library')), 56) },
    { name: zh ? '专注阅读' : 'Focus reading', tree: group('library', ...notes, 'experiments') },
  ]
  if (space === 'learning') return [
    { name: zh ? '收纳' : 'Shelf', tree: group('library', 'overview', 'documents', 'tasks', 'records') },
    { name: zh ? '阅读 + 知识网' : 'Reading + map', tree: split('row', group('overview', 'library'), group('records', 'experiments'), 64) },
    { name: zh ? '章节 + 图形库' : 'Chapters + visuals', tree: split('row', group('overview', 'experiments'), group('records')) },
  ]
  if (space === 'daily') return [
    { name: zh ? '今天' : 'Today', tree: split('row', group('records', 'documents', 'library'),
      split('column', group('tasks', 'files'), group('overview')), 58) },
    { name: zh ? '例程' : 'Routines', tree: split('row', group('overview'), group('tasks', 'files'), 64) },
    { name: zh ? '目标与日历' : 'Goals and calendar', tree: split('row', group('documents'), group('records', 'tasks')) },
    { name: zh ? '单栏' : 'One column', tree: group('tasks', 'records', 'files', 'documents', 'overview', 'library') },
  ]
  return []
}

export function defaultKey(user: string, space: WorkspaceData['space']) {
  return 'mantle:surface-default:' + user + ':' + space
}
export function preferredIndex(user: string, space: WorkspaceData['space']) {
  try { return Number(localStorage.getItem(defaultKey(user, space))) || 0 } catch { return 0 }
}
export function studioLayout(space: WorkspaceData['space'], memory: boolean, user: string, index?: number) {
  const list = studioPresets(space, memory, true)
  return (list[index ?? preferredIndex(user, space)] ?? list[0])?.tree ?? group('overview')
}
