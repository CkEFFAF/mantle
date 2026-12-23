import { useQuery } from '@tanstack/react-query'
import { workspaceFeatures } from '../auth/features'
import { captions, HomeContent } from './home-views'
import type { HomeView } from './home-views'
import { Link } from '@tanstack/react-router'
import { useWorkbench } from '../workbench/layout'
import { Settings2, ArrowUpRight, Maximize, Maximize2, Minimize2, MoreHorizontal, Pin, Plus, X } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { DragEvent, PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import type { Workspace } from './data'
import { restoreWorkspaceView, WorkspaceFullscreenButton, workspaceDialogIsOpen } from './display'
import { StudyTab, studyPanel } from '../learning/panels'
import { Panel, PanelIcon, useLabel } from './panels'
import type { Context } from './panels'
import { TabMenu } from './tab-menu'
import type { ChangeLayout, MenuTarget } from './tab-menu'
import dock from './dock.module.css'
import { containing, dropZone, fit, groups, minimumWidth, move, splitRange, tabs } from './tree'
import type { Edge, Group, Split, Tree } from './tree'
import styles from './layouts.module.css'

type Base = { store: Workspace; ctx: Context; mobile: boolean; add: (anchor?: string) => void }
type Props = Base & {
  menu: (target: MenuTarget) => void
  moving?: string
  change: ChangeLayout
  fullscreenTab?: string
  fullscreen: (id: string, trigger: HTMLElement) => void
}
const mime = 'application/x-mantle-tab'
const directions = ['left', 'right', 'top', 'bottom'] as const

function edgeAt(event: DragEvent): Edge {
  const rect = event.currentTarget.getBoundingClientRect()
  const x = (event.clientX - rect.left) / rect.width
  const y = (event.clientY - rect.top) / rect.height
  return dropZone(x, y)
}

function menuTarget(element: HTMLElement, x?: number, y?: number): MenuTarget {
  const rect = element.getBoundingClientRect()
  return { id: element.dataset.tab ?? '', x: x ?? rect.left, y: y ?? rect.bottom,
    trigger: element.querySelector('button') ?? element, href: element.querySelector('a')?.href ?? '' }
}

function Divider({ node, store, size, inert }: { node: Split; store: Workspace; size: number; inert: boolean }) {
  const { t } = useTranslation()
  const horizontal = node.dir === 'row'
  const start = useRef<{ point: number; size: number; length: number } | null>(null)
  const move = (element: HTMLElement, value: number) => {
    const parent = element.parentElement
    if (!parent) return
    const [min, max] = splitRange(node, horizontal ? parent.clientWidth : parent.clientHeight)
    store.getState().resize(node, Math.max(min, Math.min(max, value)))
  }
  const point = (event: PointerEvent) => horizontal ? event.clientX : event.clientY
  return <div className={styles.divider} inert={inert} tabIndex={0} role="separator" aria-label={t('layouts.resize')}
    aria-orientation={horizontal ? 'vertical' : 'horizontal'} aria-valuenow={Math.round(size)} aria-valuemin={10} aria-valuemax={90}
    onDoubleClick={event => move(event.currentTarget, 50)}
    onKeyDown={(event) => {
      const offset = event.key === (horizontal ? 'ArrowLeft' : 'ArrowUp') ? -5
        : event.key === (horizontal ? 'ArrowRight' : 'ArrowDown') ? 5 : 0
      if (!offset) return
      event.preventDefault()
      move(event.currentTarget, size + offset)
    }}
    onPointerDown={(event) => {
      const rect = event.currentTarget.parentElement?.getBoundingClientRect()
      if (!rect || event.button !== 0) return
      event.currentTarget.setPointerCapture(event.pointerId)
      start.current = { point: point(event), size, length: (horizontal ? rect.width : rect.height) - 6 }
    }}
    onPointerMove={(event) => {
      const drag = start.current
      if (!drag || !event.currentTarget.hasPointerCapture(event.pointerId)) return
      move(event.currentTarget, drag.size + 100 * (point(event) - drag.point) / drag.length)
    }}
    onLostPointerCapture={() => { start.current = null }} />
}

function Pane({ node, ctx, store, mobile, menu, moving, add, change, fullscreenTab, fullscreen, locked = false }: Props & {
  node: Group; locked?: boolean
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const label = useLabel(ctx)
  const [edge, hint] = useState<Edge | null>(null)
  const { open, drop, toggle, remove, maximized, tree, pin, pinned, showFullscreenTab } = useStore(store)
  const target = node.active
  const expanded = !locked && fullscreenTab === target
  const restore = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => { if (expanded) restore.current?.focus({ preventScroll: true }) }, [expanded])
  const { settings } = useWorkbench()
  const focus = useStore(store, state => state.focus)
  const features = useQuery(workspaceFeatures)
  const home = (!ctx.space || ctx.space === 'home') && !ctx.scope && !locked && !mobile
  const saved = useStore(store, state => state.saved)
  const [utility, show] = useState<HomeView | undefined>(() =>
    home && !saved && target === 'overview' && !ctx.chats.length ? 'start' : undefined)
  const selected = !expanded && home && utility && target === (utility === 'inbox' ? 'tasks' : 'overview') &&
    (utility !== 'triggers' || features.data?.approvals) && (utility !== 'imports' || ctx.memory) ? utility : undefined
  function extra(view: HomeView) {
    const anchor = view === 'inbox' ? 'tasks' : 'overview'
    if (!home || !node.tabs.includes(anchor)) return null
    return <div className={styles.tab} data-active={selected === view}>
      <button className={styles.tabText} aria-pressed={selected === view}
        onClick={() => { open(anchor); show(view) }}><span>{t(captions[view])}</span></button>
    </div>
  }
  const activeTab = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const active = activeTab.current
    const list = active?.parentElement
    if (!active || !list) return
    const reveal = () => {
      const rect = active.getBoundingClientRect()
      const bounds = list.getBoundingClientRect()
      if (rect.left < bounds.left) list.scrollLeft += rect.left - bounds.left
      else if (rect.right > bounds.right) list.scrollLeft += rect.right - bounds.right
    }
    reveal()
    const observer = new ResizeObserver(reveal)
    observer.observe(list)
    return () => observer.disconnect()
  }, [target, selected])
  const visibleEdge = moving && edge && tree && (edge === 'center' || move(tree, moving, target, edge) !== tree) ? edge : null
  const zones = zh ? { left: '向左拆分', right: '向右拆分', top: '向上拆分', bottom: '向下拆分', center: '合并到此栏' }
    : { left: 'Split left', right: 'Split right', top: 'Split above', bottom: 'Split below', center: 'Join this group' }
  const canDrag = !mobile && !maximized && !locked && !fullscreenTab
  const siblings = groups(tree).filter((item) => !item.tabs.includes(target))
  const splittable = (containing(tree, target)?.tabs.length ?? 0) > 1 && groups(tree).length < 6
  const start = (event: DragEvent, id: string) => {
    event.dataTransfer.setData(mime, id)
    const href = event.currentTarget.querySelector('a')?.href
    if (href) event.dataTransfer.setData('text/uri-list', href)
    event.dataTransfer.effectAllowed = 'copyMove'
  }
  const accept = (event: DragEvent) => canDrag && event.dataTransfer.types.includes(mime)
  function place(event: DragEvent, anchor: string, where: Edge) {
    if (!accept(event)) return
    event.preventDefault()
    event.stopPropagation()
    hint(null)
    const id = event.dataTransfer.getData(mime)
    if (!id || !tree || !containing(tree, id) || moving !== id) return
    change(() => drop(id, anchor, where))
  }
  const title = label(target)
  return <section className={styles.group} data-current={node.tabs.includes(focus)} data-edge={visibleEdge ?? undefined}
    role={expanded ? 'dialog' : undefined} aria-modal={expanded || undefined}
    aria-label={expanded ? (zh ? '全屏：' : 'Fullscreen: ') + title : title}
    data-tab-fullscreen={expanded ? target : undefined} inert={!!fullscreenTab && !expanded}
    onDragOver={(event) => {
      if (accept(event)) { event.preventDefault(); event.dataTransfer.dropEffect = 'move'; hint(edgeAt(event)) }
    }}
    onDragLeave={(event) => {
      if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) hint(null)
    }}
    onDrop={(event) => place(event, target, edgeAt(event))}>
    {visibleEdge && moving && <div className={dock.hint} data-zone={visibleEdge}>
      <span>{label(moving)}</span><strong>{zh ? '松开 · ' : 'Drop · '}{zones[visibleEdge]}</strong>
    </div>}
    {expanded && <header className={styles.tabFullscreenHeader}>
      <PanelIcon id={target} ctx={ctx} /><strong title={title}>{title}</strong>
      <WorkspaceFullscreenButton />
      <button ref={restore} type="button" aria-label={zh ? '退出标签全屏' : 'Exit tab fullscreen'}
        onClick={() => showFullscreenTab()}><Minimize2 size={16} />{zh ? '还原' : 'Restore'}<kbd>Esc</kbd></button>
    </header>}
    <div className={styles.tabs} inert={expanded}>
      <div className={styles.tabList} role="group" aria-label={t('layouts.tabs')}
        onWheel={event => {
          const list = event.currentTarget
          if (!event.ctrlKey && !event.metaKey && Math.abs(event.deltaY) > Math.abs(event.deltaX) && list.scrollWidth > list.clientWidth) {
            list.scrollLeft += event.deltaY * (event.deltaMode === 1 ? 16 : 1)
          }
        }}>
        {extra('start')}
        {node.tabs.map((id) => <div key={id} ref={target === id ? activeTab : undefined} className={styles.tab} data-active={!selected && target === id} data-tab={id} data-pinned={pinned.includes(id) || undefined}
          onContextMenu={event => {
            if (mobile || locked) return
            event.preventDefault()
            menu(menuTarget(event.currentTarget, event.clientX, event.clientY))
          }}
          onKeyDown={event => {
            if (mobile || locked || !(event.key === 'ContextMenu' || event.shiftKey && event.key === 'F10')) return
            event.preventDefault()
            menu(menuTarget(event.currentTarget))
          }}
          draggable={canDrag} onDragStart={(event) => start(event, id)} onDragEnd={() => hint(null)}
          onDragOver={(event) => { if (accept(event)) { event.stopPropagation(); event.preventDefault(); hint('center') } }}
          onDrop={(event) => place(event, id, 'center')}>
          <button aria-pressed={!selected && target === id} className={styles.tabText} title={label(id)}
            onClick={() => { show(undefined); open(id) }} onDoubleClick={() => { if (!mobile && !locked) toggle(id) }}>
            <PanelIcon id={id} ctx={ctx} /><span>{label(id)}</span>
          </button>
          <Link to="/p/$panel" params={{ panel: id }} search={{ scope: ctx.scope, space: ctx.space }} target="_blank" rel="noopener noreferrer"
            aria-label={t('layouts.detach', { name: label(id) })} title={t('layouts.link')}>
            <ArrowUpRight size={14} />
          </Link>
          {!mobile && !locked && (pinned.includes(id)
            ? <button aria-label={(zh ? '取消固定 ' : 'Unpin ') + label(id)} onClick={() => pin(id)}><Pin size={12} /></button>
            : <button aria-label={t('layouts.close', { name: label(id) })} onClick={() => remove(id)}>
            <X size={13} />
          </button>)}
        </div>)}
        {ctx.memory && extra('imports')}
        {features.data?.approvals && extra('triggers')}
        {extra('inbox')}
        {settings.page && node.tabs.includes(focus) && !locked && <div className={styles.tab} data-settings-tab>
          <button className={styles.tabText} aria-pressed="false" onClick={() => settings.open()}>
            <Settings2 size={14} /><span>{t('m2.settings')}</span></button>
          <button aria-label={t('layouts.close', { name: t('m2.settings') })} onClick={settings.close}><X size={13} /></button>
        </div>}
      </div>
      {canDrag && <button aria-label={(zh ? '添加视图到 ' : 'Add view to ') + label(target)}
        title={zh ? '添加视图' : 'Add view'} onClick={() => add(target)}><Plus size={15} /></button>}
      {canDrag && (splittable || siblings.length > 0) && <label className={styles.arrange} title={t('layouts.arrange')}>
        <MoreHorizontal size={17} />
        <select aria-label={t('layouts.arrange')} value="" onChange={(event) => {
          const value = event.target.value
          const direction = directions.find((dir) => dir === value)
          if (direction) change(() => drop(target, target, direction))
          else if (value) change(() => drop(target, value, 'center'))
        }}>
          <option value="" disabled>{t('layouts.arrange')}</option>
          {splittable && directions.map((dir) => <option key={dir} value={dir}>{t('layouts.' + (dir === 'bottom' ? 'below' : dir))}</option>)}
          {siblings.map((item) => <option key={item.active} value={item.active}>
            {t('layouts.join', { name: label(item.active) })}
          </option>)}
        </select>
      </label>}
      {!mobile && !locked && maximized && <WorkspaceFullscreenButton />}
      {!mobile && !locked && <button type="button" aria-label={zh ? '全屏当前标签' : 'Fullscreen current tab'}
        title={zh ? '全屏当前标签' : 'Fullscreen current tab'} onClick={event => fullscreen(target, event.currentTarget)}>
        <Maximize size={15} />
      </button>}
      {!mobile && !locked && <button aria-label={maximized ? t('layouts.restore') + ' · Esc' : t('layouts.maximize') + (zh ? ' · 专注模式' : ' · Focus mode')}
        title={maximized ? t('layouts.restore') + ' · Esc' : zh ? '专注模式' : 'Focus mode'} className={maximized ? styles.exit : undefined}
        onClick={() => toggle(target)}>{maximized ? <><Minimize2 size={15} />{t('layouts.restore')} · Esc</> : <Maximize2 size={15} />}</button>}
    </div>
    {ctx.space === 'learning' && node.tabs.map(id => {
      const item = studyPanel(id, true)
      return item && <StudyTab key={id} view={item.view} active={id === target} preload={ctx.studio && target === 'library' && item.view === 'lib'} />
    })}
    {ctx.space === 'learning' && studyPanel(target, true) ? null : selected ? <HomeContent view={selected} ctx={ctx} show={show} />
      : <Panel key={target} id={target} ctx={ctx} open={(id) => open(id, target)} />}
  </section>
}

function Branch({ tree, view, ...props }: Props & { tree: Tree; view: Tree }) {
  if (tree.type === 'group') return <Pane node={view.type === 'group' ? view : tree} {...props} />
  // Preserve the active leaf's React path when focus or a small viewport
  // temporarily projects this split as a single stack of tabs.
  if (view.type === 'group') {
    const left = !!containing(tree.children[0], view.active)
    return <div className={styles.split}>
      {left && <Branch key="a" tree={tree.children[0]} view={view} {...props} />}
      {!left && <Branch key="b" tree={tree.children[1]} view={view} {...props} />}
    </div>
  }
  const tracks = 'minmax(0,' + view.sizes[0] + 'fr) 6px minmax(0,' + view.sizes[1] + 'fr)'
  return <div className={styles.split} data-dir={tree.dir}
    style={tree.dir === 'row' ? { gridTemplateColumns: tracks } : { gridTemplateRows: tracks }}>
    <Branch key="a" tree={tree.children[0]} view={view.children[0]} {...props} />
    <Divider node={tree} size={view.sizes[0]} store={props.store} inert={!!props.fullscreenTab} />
    <Branch key="b" tree={tree.children[1]} view={view.children[1]} {...props} />
  </div>
}

export function Grid({ store, ctx, mobile, add }: Base) {
  const { t } = useTranslation()
  const area = useRef<HTMLDivElement>(null)
  const [{ width, height }, measure] = useState({ width: 0, height: 0 })
  const { tree, focus, maximized, placement, fullscreenTab } = useStore(store)
  const fullscreenGroup = !mobile && fullscreenTab ? containing(tree, fullscreenTab) : undefined
  const overlayId = fullscreenGroup ? fullscreenTab : undefined
  const [moving, drag] = useState<string>()
  const [target, menu] = useState<MenuTarget>()
  const closeMenu = useCallback(() => menu(undefined), [])
  const [undo, remember] = useState<{ tree: Tree; focus: string; after: Tree }>()
  const zh = useTranslation().i18n.language.startsWith('zh')
  const resumeFocus = useRef<{ id: string; trigger: HTMLElement }>(null)
  function fullscreen(id: string, trigger: HTMLElement) {
    resumeFocus.current = { id, trigger }
    store.getState().showFullscreenTab(id)
  }
  useLayoutEffect(() => {
    if (overlayId || !resumeFocus.current) return
    const { id, trigger } = resumeFocus.current
    resumeFocus.current = null
    const element = trigger.isConnected && trigger.getClientRects().length ? trigger
      : area.current?.querySelector<HTMLElement>('[data-tab="' + CSS.escape(id) + '"] button')
    element?.focus({ preventScroll: true })
  }, [overlayId])
  const change: ChangeLayout = useCallback(run => {
    const before = store.getState()
    run()
    const after = store.getState().tree
    if (before.tree && after && after !== before.tree) remember({ tree: before.tree, focus: before.focus, after })
  }, [store])
  useEffect(() => {
    if (!undo) return
    const timer = window.setTimeout(() => remember(undefined), 5500)
    return () => window.clearTimeout(timer)
  }, [undo])
  useEffect(() => {
    if (mobile || maximized || overlayId) return
    function shortcut(event: KeyboardEvent) {
      if (area.current?.closest('[inert]') || !(event.metaKey || event.ctrlKey) || event.key !== '\\' || event.altKey || event.isComposing ||
        event.defaultPrevented || document.querySelector('[role=dialog],[role=alertdialog],[role=menu],dialog[open]') ||
        event.target instanceof HTMLElement && (event.target.isContentEditable || event.target.closest('input,textarea,select'))) return
      const { tree, focus, drop } = store.getState()
      const id = event.target instanceof HTMLElement && event.target.closest<HTMLElement>('[data-tab]')?.dataset.tab || focus
      const current = containing(tree, id)
      if (!current || groups(tree).length >= 6) return
      event.preventDefault()
      if (current.tabs.length > 1) change(() => drop(id, id, 'right'))
      else {
        const tab = area.current?.querySelector<HTMLElement>('[data-tab="' + CSS.escape(id) + '"]')
        if (tab) menu({ ...menuTarget(tab), pick: 'right' })
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [mobile, maximized, overlayId, store, change])

  useLayoutEffect(() => {
    const element = area.current
    if (!element) return
    measure({ width: element.clientWidth, height: element.clientHeight })
    const start = (event: globalThis.DragEvent) => {
      if (event.dataTransfer?.types.includes(mime) && event.target instanceof HTMLElement && element.contains(event.target)) {
        element.dataset.moving = 'true'
        drag(event.target.closest<HTMLElement>('[data-tab]')?.dataset.tab)
      }
    }
    const end = () => { delete element.dataset.moving; drag(undefined) }
    const finish = () => requestAnimationFrame(end)
    // React sets the tab MIME type at the root, after bubbling past the grid.
    window.addEventListener('dragstart', start)
    window.addEventListener('dragend', end, true)
    window.addEventListener('drop', finish, true)
    const observer = new ResizeObserver(([entry]) => { if (entry) measure({ width: entry.contentRect.width, height: entry.contentRect.height }) })
    observer.observe(element)
    return () => {
      observer.disconnect()
      window.removeEventListener('dragstart', start)
      window.removeEventListener('dragend', end, true)
      window.removeEventListener('drop', finish, true)
    }
  }, [])
  const full = !mobile && maximized ? containing(tree, maximized) : undefined
  useLayoutEffect(() => {
    if (!full && !overlayId) return
    function restore(event: KeyboardEvent) {
      if (area.current?.closest('[inert]') || event.key !== 'Escape' || event.isComposing || event.defaultPrevented ||
        workspaceDialogIsOpen() || (!overlayId && event.target instanceof HTMLElement &&
          (event.target.isContentEditable || event.target.closest('input,textarea,select')))) return
      if (restoreWorkspaceView(store)) event.preventDefault()
    }
    window.addEventListener('keydown', restore)
    return () => window.removeEventListener('keydown', restore)
  }, [full, overlayId, store])
  const chat = full && !full.active.startsWith('chat:') && placement !== 'hidden'
    ? tabs(tree).find((id) => id.startsWith('chat:') && !full.tabs.includes(id)) : undefined
  const position = placement === 'side' && width < 726 ? 'bottom' : placement
  const view = fullscreenGroup && full !== undefined && full !== fullscreenGroup ? fullscreenGroup : full
  const props = { store, ctx, mobile, moving, change, menu, add, fullscreenTab: overlayId, fullscreen }
  return <div className={styles.area} ref={area} data-focus={full ? true : undefined}
    data-wide={!mobile && tree && minimumWidth(tree) >= 1092 || undefined} data-place={chat ? position : undefined}>
    {width === 0 && ctx.space === 'learning' ? null : tree
      ? <Branch {...props} tree={tree} view={view ?? fit(tree, width, focus, mobile, height)} />
      : <div className={styles.center}><button className={styles.primary} onClick={() => add()}>{t('layouts.add')}</button></div>}
    {target && !overlayId && <TabMenu target={target} ctx={ctx} store={store} close={closeMenu} change={change} fullscreen={fullscreen} />}
    {undo && undo.after === tree && !full && !overlayId && <div className={dock.undo} role="status">
      {zh ? '已调整布局' : 'Layout updated'}
      <button onClick={() => {
        store.setState({ tree: undo.tree, focus: undo.focus })
        remember(undefined)
      }}>{zh ? '撤销' : 'Undo'}</button>
    </div>}
    {chat && <div className={styles.companion}><Pane {...props} locked node={{ type: 'group', active: chat, tabs: [chat] }} /></div>}
  </div>
}
