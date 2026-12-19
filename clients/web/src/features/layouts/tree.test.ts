import { afterEach, describe, expect, it } from 'vitest'
import { workspaceStore } from './data'
import type { Saved } from './data'
import { activate, close, containing, dropZone, minimumWidth, fit, group, groups, isTree, move, preset, resize, split, tabs } from './tree'

const chat = 'chat:01937fc9-2900-7000-8000-000000000004'
const original = split('row', group('overview', 'usage'), split('column', group('tasks'), group(chat)), 52)
const key = 'layout-test'
afterEach(() => localStorage.removeItem(key))

describe('layout tree', () => {
  it('fits short panes without saving temporary ratios or discarding inactive tabs', () => {
    const stacked = split('column', group('overview'), group('tasks'), 85)
    const short = fit(stacked, 800, 'tasks', false, 385)
    expect(short).toMatchObject({ type: 'group', active: 'tasks', tabs: ['overview', 'tasks'] })
    const even = fit(stacked, 800, 'tasks', false, 386)
    expect(even).toMatchObject({ sizes: [50, 50] })
    expect(fit(stacked, 800, 'tasks', false, 1500)).toBe(stacked)
    expect(stacked.sizes).toEqual([85, 15])
  })

  it('selects one drop direction and fits the third column without mutating saved sizes', () => {
    expect([dropZone(.1,.5), dropZone(.5,.15), dropZone(.5,.5), dropZone(.7,.5), dropZone(.6,.93)])
      .toEqual(['left', 'top', 'center', 'right', 'bottom'])
    const columns = split('row', split('row', group('overview'), group('tasks')), group('usage'), 45)
    expect(minimumWidth(columns)).toBe(1092)
    expect(groups(fit(columns, 1092, 'tasks'))).toHaveLength(3)
    expect(groups(fit(columns, 1090, 'tasks'))).toHaveLength(2)
    expect(columns.sizes).toEqual([45,55])
    expect(fit(columns, 700, 'tasks')).toMatchObject({ type: 'group', active: 'tasks' })
  })

  it('preserves pinned tabs and only closes peers in the target group', () => {
    const workspace = workspaceStore(key, original, [])
    workspace.getState().pin('usage')
    workspace.getState().pin('unknown')
    workspace.getState().open('memory', 'overview')
    workspace.getState().remove('usage')
    workspace.getState().closeOthers('overview')
    expect(tabs(workspace.getState().tree)).toEqual(tabs(original))
    expect(workspaceStore(key, original, []).getState().pinned).toEqual(['usage'])
    workspace.getState().pin('usage')
    workspace.getState().closeOthers('overview')
    expect(tabs(workspace.getState().tree)).toEqual(['overview','tasks',chat])
  })

  it('preserves selection across moves and prunes empty parents', () => {
    const joined = move(original, 'tasks', 'overview', 'center')
    expect(groups(joined)).toHaveLength(2)
    expect(containing(joined, 'overview')?.active).toBe('tasks')
    const aside = move(joined, 'tasks', 'tasks', 'bottom')
    expect(groups(aside)).toHaveLength(3)
    expect(close(close(aside, 'usage') ?? aside, 'overview')).toEqual(split('row', group('tasks'), group(chat), 52))
    expect(close(group('usage'), 'usage')).toBeNull()
    expect(groups(original)).toHaveLength(3)
  })

  it('uses a reversible compact projection without changing saved splits', () => {
    expect(fit(original, 720, chat)).toEqual({ type: 'group', tabs: tabs(original), active: chat })
    expect(fit(original, 1200, 'tasks')).toBe(original)
    expect(fit(original, 1200, 'tasks', true)).toMatchObject({ type: 'group', active: 'tasks' })
    expect(resize(original, original, 100)).toMatchObject({ sizes: [90, 10] })
    expect(resize(original, original, -20)).toMatchObject({ sizes: [10, 90] })
  })

  it('uses real available panels for the initial roles', () => {
    expect(tabs(preset(['Lab'], chat, false))).toEqual(['experiments', 'devices', 'tasks', chat])
    expect(tabs(preset(['Research'], undefined, true))[0]).toBe('memory')
    expect(tabs(preset(['Research'], undefined, false))[0]).toBe('overview')
  })

  it('checks the full tree including inactive and duplicate references', () => {
    expect(isTree(original)).toBe(true)
    expect(isTree(group('tasks', 'tasks'))).toBe(false)
    expect(isTree(group('tasks', 'chat:unknown'))).toBe(false)
    expect(isTree({ ...original, sizes: [80, 30] })).toBe(false)
    expect(isTree({ ...group('usage'), active: 'memory' })).toBe(false)
    expect(isTree({ ...original, extra: 'https://example.test' })).toBe(false)
    expect(isTree(split('column', original, group('usage')))).toBe(false)
    expect(activate(original, 'unknown')).toBe(original)
    expect(move(original, 'unknown', chat, 'left')).toBe(original)
    expect(move(original, chat, 'unknown', 'center')).toBe(original)
  })

  it('keeps arbitrary moves bounded and preserves every tab', () => {
    let tree = preset(['Lab'], chat, false)
    for (const id of ['overview', 'usage', 'memory']) tree = activate(tree, id)
    const initial = tabs(tree).sort()
    for (const edge of ['left', 'bottom', 'center', 'top', 'right'] as const) {
      for (const id of initial) {
        for (const anchor of initial) {
          tree = move(tree, id, anchor, edge)
          expect(isTree(tree)).toBe(true)
          expect(tabs(tree).sort()).toEqual(initial)
        }
      }
    }
  })
})

describe('resume', () => {
  const saved: Saved = { id: 'example', name: 'Private name', tree: original, is_default: true, version: 1, updated_at: '' }
  it('isolates cache keys, excludes private titles and prefers a new server revision', () => {
    const store = workspaceStore(key, group('devices'), [saved])
    store.getState().open('usage')
    expect(localStorage.getItem(key)).not.toContain(saved.name)
    expect(workspaceStore(key, group('devices'), [saved]).getState().tree).toEqual(activate(original, 'usage'))
    expect(workspaceStore(key + '-other', group('devices'), []).getState().tree).toEqual(group('devices'))
    expect(workspaceStore(key, original, [{ ...saved, version: 2, tree: group('tasks') }]).getState().tree).toEqual(group('tasks'))
    store.getState().configure({ resume: false, placement: 'hidden' })
    expect(localStorage.getItem(key)).not.toContain(chat)
    expect(workspaceStore(key, original, [saved]).getState()).toMatchObject({ tree: original, placement: 'hidden' })
  })

  it('keeps mobile panel selection out of the desktop workspace', () => {
    const desktop = workspaceStore(key, original, [saved])
    desktop.getState().open('devices')
    const mobile = workspaceStore(key, original, [saved], true)
    mobile.getState().open('memory')
    expect(workspaceStore(key, original, [saved]).getState().tree).toEqual(desktop.getState().tree)
  })

  it('ignores malformed browser data and bounds maximized state', () => {
    localStorage.setItem(key, '{invalid')
    const store = workspaceStore(key, original, [])
    store.getState().toggle('tasks')
    expect(store.getState().maximized).toBe('tasks')
    store.getState().remove('tasks')
    expect(store.getState().maximized).toBeUndefined()
    store.getState().load(saved)
    expect(store.getState().tree).toEqual(original)
  })
})
