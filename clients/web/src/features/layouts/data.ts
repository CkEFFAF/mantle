import { queryOptions } from '@tanstack/react-query'
import { createStore } from 'zustand/vanilla'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { m2Key } from '../workbench/queries'
import { activate, close, containing, firstGroup, groups, isTree, move, resize, tabs } from './tree'
import type { Edge, Placement, Split, Tree } from './tree'

export type Saved = Omit<components['schemas']['LayoutReply'], 'tree'> & { tree: Tree }
export type Draft = { scope_id?: string; name: string; is_default: boolean; tree: Tree }
export function layoutsQuery(user: string, scope?: string) {
  return queryOptions({
    queryKey: [...m2Key(user), 'layouts', scope ?? null],
    queryFn: async ({ signal }) => {
      const result: Saved[] = []
      let cursor: string | undefined
      do {
        const page: components['schemas']['LayoutPage'] = responseData(await api.GET('/v1/layouts', {
          signal, params: { query: { scope_id: scope, limit: 200, cursor } },
        }))
        for (const item of page.items) {
          if (!isTree(item.tree)) throw new Error('Invalid layout')
          result.push({ ...item, tree: item.tree })
        }
        cursor = page.next_cursor ?? undefined
      } while (cursor)
      return result
    },
    retry: false,
    refetchOnMount: 'always',
  })
}

const params = (item: Saved) => ({ path: { layout_id: item.id } })

export async function saveLayout(draft: Draft, key: string, target?: Saved): Promise<Saved> {
  const headers = { 'Idempotency-Key': key }
  const item = target
    ? responseData(await api.PUT('/v1/layouts/{layout_id}', {
        params: params(target), headers, body: { ...draft, version: target.version },
      }))
    : responseData(await api.POST('/v1/layouts', { headers, body: draft }))
  if (!isTree(item.tree)) throw new Error('Invalid layout')
  return { ...item, tree: item.tree }
}

export async function deleteLayout(item: Saved, key: string) {
  requireOk(await api.DELETE('/v1/layouts/{layout_id}', {
    params: { ...params(item), query: { version: item.version } }, headers: { 'Idempotency-Key': key },
  }))
}

export type Options = {
  resume: boolean
  placement: Placement
}
export type Snapshot = {
  tree: Tree | null
  saved?: Saved
  focus: string
  maximized?: string
  // Tab-level full screen covers the whole window, not only the panel area. Esc restores.
  full?: string
  // Pinned tabs stay first in their group and are skipped by "close others" and "close right".
  pinned: string[]
}
type Actions = {
  open: (id: string, anchor?: string) => void
  remove: (id: string) => void
  removeMany: (ids: string[]) => void
  pin: (id: string) => void
  fullscreen: (id?: string) => void
  drop: (id: string, target: string, edge: Edge) => void
  toggle: (id: string) => void
  resize: (target: Split, percent: number) => void
  load: (item?: Saved) => void
  configure: (options: Options) => void
}

function read(key: string): Record<string, unknown> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? '{}')
    if (value && typeof value === 'object') return value as Record<string, unknown>
  } catch { /* Browser storage may be disabled. */ }
  return {}
}

function snapshot(tree: Tree, saved?: Saved, pinned: string[] = []): Snapshot {
  const open = new Set(tabs(tree))
  return { tree, saved, focus: firstGroup(tree).active, maximized: undefined, full: undefined, pinned: pinned.filter((id) => open.has(id)) }
}

function pins(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string').slice(0, 24) : []
}

// Keep layout-only metadata on this browser. Names, titles, chat text and credentials
// never enter this cache. A new server revision takes precedence over a stale snapshot.
export function workspaceStore(key: string, fallback: Tree, saved: Saved[], temporary = false) {
  const raw = read(key)
  const options: Options = {
    resume: raw.resume !== false,
    placement: raw.placement === 'bottom' || raw.placement === 'floating' || raw.placement === 'hidden'
      ? raw.placement : 'side',
  }
  const current = saved.find((item) => item.id === raw.id)
  const initial = saved.find((item) => item.is_default)
  let start = snapshot(initial?.tree ?? fallback, initial)
  if (options.resume && isTree(raw.tree)
    && (raw.id ? current && current.version === raw.version : !initial || raw.custom === true)) {
    start = snapshot(raw.tree, current, pins(raw.pinned))
    if (typeof raw.focus === 'string' && containing(raw.tree, raw.focus)) start.focus = raw.focus
  }

  const store = createStore<Snapshot & Options & Actions>((set) => ({
    ...options, ...start,
    open: (id, anchor) => set(({ tree, focus, maximized }) => {
      const changed = activate(tree, id, anchor ?? maximized ?? focus)
      if (!containing(changed, id)) return {}
      return { tree: changed, focus: id, maximized: maximized ? id : undefined }
    }),
    remove: (id) => set(({ tree, focus, maximized, full, pinned }) => {
      if (!tree) return {}
      const rest = close(tree, id)
      return { tree: rest, focus: containing(rest, focus)?.active ?? groups(rest)[0]?.active ?? '',
        maximized: maximized === id ? undefined : maximized, full: full === id ? undefined : full,
        pinned: pinned.filter((item) => item !== id) }
    }),
    removeMany: (ids) => set(({ tree, focus, maximized, full, pinned }) => {
      let rest = tree
      for (const id of ids) rest = rest && close(rest, id)
      const gone = (id?: string) => !!id && ids.includes(id)
      return { tree: rest, focus: containing(rest, focus)?.active ?? groups(rest)[0]?.active ?? '',
        maximized: gone(maximized) ? undefined : maximized, full: gone(full) ? undefined : full,
        pinned: pinned.filter((item) => !ids.includes(item)) }
    }),
    pin: (id) => set(({ tree, pinned }) => !containing(tree, id) ? {}
      : { pinned: pinned.includes(id) ? pinned.filter((item) => item !== id) : [...pinned, id] }),
    fullscreen: (id) => set(({ tree }) => !id ? { full: undefined }
      : containing(tree, id) ? { tree: activate(tree, id), focus: id, full: id } : {}),
    drop: (id, anchor, edge) => set(({ tree }) =>
      tree ? { tree: move(tree, id, anchor, edge), focus: id, maximized: undefined } : {}),
    toggle: (id) => set(({ tree, maximized }) => ({
      tree: activate(tree, id), focus: id, maximized: maximized ? undefined : id,
    })),
    resize: (target, percent) => set(({ tree }) => tree ? { tree: resize(tree, target, percent) } : {}),
    load: (item) => set(({ pinned }) => snapshot(item?.tree ?? fallback, item, pinned)),
    configure: (value) => set(value),
  }))
  if (temporary) return store
  store.subscribe(({ tree, focus, saved, resume, placement, pinned }) => {
    const custom = JSON.stringify(tree) !== JSON.stringify(fallback)
    const meta = resume && tree ? { tree, focus, id: saved?.id, version: saved?.version, custom } : {}
    try {
      localStorage.setItem(key, JSON.stringify({ resume, placement, ...meta, ...(pinned.length ? { pinned } : {}) }))
    } catch { /* Explicit saves still work without browser storage. */ }
  })
  return store
}

export type Workspace = ReturnType<typeof workspaceStore>
export function changed(state: Snapshot, fallback: Tree) {
  return JSON.stringify(state.tree) !== JSON.stringify(state.saved?.tree ?? fallback)
}

export function canAdd(tree: Tree | null, id: string) {
  return tabs(tree).length < 24 || !!containing(tree, id)
}
