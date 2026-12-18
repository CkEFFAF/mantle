import { afterEach, describe, expect, it } from 'vitest'
import { workspaceStore } from './data'
import type { Saved } from './data'
import { activate, close, containing, fit, group, groups, isTree, move, preset, resize, split, tabs } from './tree'

const chat = 'chat:01937fc9-2900-7000-8000-000000000004'
const original = split('row', group('overview', 'usage'), split('column', group('tasks'), group(chat)), 52)
const key = 'layout-test'
afterEach(() => localStorage.removeItem(key))

describe('layout tree', () => {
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

describe('tab pins, bulk close and full screen', () => {
  it('pins tabs, skips them when closing others and remembers them on this browser', () => {
    const store = workspaceStore(key, original, [])
    store.getState().pin('usage')
    expect(store.getState().pinned).toEqual(['usage'])
    store.getState().removeMany(['overview', 'tasks'])
    expect(tabs(store.getState().tree)).toEqual(['usage', chat])
    expect(store.getState().pinned).toEqual(['usage'])
    expect(workspaceStore(key, original, []).getState().pinned).toEqual(['usage'])
    store.getState().remove('usage')
    expect(store.getState().pinned).toEqual([])
    store.getState().pin('missing')
    expect(store.getState().pinned).toEqual([])
  })

  it('opens one tab full screen and clears it when that tab closes', () => {
    const store = workspaceStore(key, original, [], true)
    store.getState().fullscreen('tasks')
    expect(store.getState()).toMatchObject({ full: 'tasks', focus: 'tasks' })
    store.getState().fullscreen()
    expect(store.getState().full).toBeUndefined()
    store.getState().fullscreen('usage')
    expect(containing(store.getState().tree, 'usage')?.active).toBe('usage')
    store.getState().remove('usage')
    expect(store.getState().full).toBeUndefined()
    store.getState().fullscreen('missing')
    expect(store.getState().full).toBeUndefined()
  })

  it('drops pins that no longer exist in a resumed tree', () => {
    localStorage.setItem(key, JSON.stringify({ tree: original, custom: true, pinned: ['usage', 'gone', 3] }))
    expect(workspaceStore(key, group('overview'), []).getState().pinned).toEqual(['usage'])
  })
})
