import { Link, useRouter } from '@tanstack/react-router'
import { ArrowUpRight, Expand, Maximize2, Minimize2, MoreHorizontal, Pin, Shrink, X } from 'lucide-react'
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { DragEvent, PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import type { Workspace } from './data'
import { Panel, PanelIcon, useLabel } from './panels'
import type { Context } from './panels'
import { containing, fit, groups, tabs } from './tree'
import type { Edge, Group, Split, Tree } from './tree'
import styles from './layouts.module.css'

type Props = { store: Workspace; ctx: Context; mobile: boolean }
const mime = 'application/x-mantle-tab'
const directions = ['left', 'right', 'top', 'bottom'] as const

function edgeAt(event: DragEvent): Edge {
  const rect = event.currentTarget.getBoundingClientRect()
  const x = (event.clientX - rect.left) / rect.width
  const y = (event.clientY - rect.top) / rect.height
  const nearest = Math.min(x, 1 - x, y, 1 - y)
  return nearest > 0.22 ? 'center' : x === nearest ? 'left' : 1 - x === nearest ? 'right' : y === nearest ? 'top' : 'bottom'
}

function Divider({ node, store }: { node: Split; store: Workspace }) {
  const { t } = useTranslation()
  const horizontal = node.dir === 'row'
  const start = useRef<{ point: number; size: number; length: number } | null>(null)
  const move = (value: number) => store.getState().resize(node, value)
  const point = (event: PointerEvent) => horizontal ? event.clientX : event.clientY
  return <div className={styles.divider} tabIndex={0} role="separator" aria-label={t('layouts.resize')}
    aria-orientation={horizontal ? 'vertical' : 'horizontal'} aria-valuenow={node.sizes[0]} aria-valuemin={10} aria-valuemax={90}
    onKeyDown={(event) => {
      const offset = event.key === (horizontal ? 'ArrowLeft' : 'ArrowUp') ? -5
        : event.key === (horizontal ? 'ArrowRight' : 'ArrowDown') ? 5 : 0
      if (!offset) return
      event.preventDefault()
      const width = event.currentTarget.parentElement?.clientWidth
      const min = horizontal && width ? Math.ceil(36000 / (width - 6)) : 10
      move(Math.max(min, Math.min(100 - min, node.sizes[0] + offset)))
    }}
    onPointerDown={(event) => {
      const rect = event.currentTarget.parentElement?.getBoundingClientRect()
      if (!rect || event.button !== 0) return
      event.currentTarget.setPointerCapture(event.pointerId)
      start.current = { point: point(event), size: node.sizes[0], length: (horizontal ? rect.width : rect.height) - 6 }
    }}
    onPointerMove={(event) => {
      const drag = start.current
      if (!drag || !event.currentTarget.hasPointerCapture(event.pointerId)) return
      const min = horizontal ? Math.ceil(36000 / drag.length) : 10
      move(Math.max(min, Math.min(100 - min, drag.size + 100 * (point(event) - drag.point) / drag.length)))
    }}
    onLostPointerCapture={() => { start.current = null }} />
}

type Menu = { id: string; x: number; y: number }

function TabMenu({ menu, ctx, store, node, close }: { menu: Menu; ctx: Context; store: Workspace; node: Group; close: () => void }) {
  const { t } = useTranslation()
  const router = useRouter()
  const label = useLabel(ctx)
  const ref = useRef<HTMLDivElement>(null)
  const { drop, toggle, remove, removeMany, pin, fullscreen, maximized, pinned, tree } = useStore(store)
  const { id } = menu
  const order = sorted(node.tabs, pinned)
  const index = order.indexOf(id)
  const others = order.filter((tab) => tab !== id && !pinned.includes(tab))
  const right = order.slice(index + 1).filter((tab) => !pinned.includes(tab))
  const splittable = node.tabs.length > 1 && groups(tree).length < 6
  const [position, place] = useState({ left: menu.x, top: menu.y })
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    const { width, height } = element.getBoundingClientRect()
    place({ left: Math.max(8, Math.min(innerWidth - width - 8, menu.x)), top: Math.max(8, Math.min(innerHeight - height - 8, menu.y)) })
    element.querySelector<HTMLButtonElement>('[role=menuitem]')?.focus()
  }, [menu])
  useEffect(() => {
    function outside(event: Event) { if (!ref.current?.contains(event.target as Node)) close() }
    addEventListener('pointerdown', outside, true)
    addEventListener('resize', close)
    return () => { removeEventListener('pointerdown', outside, true); removeEventListener('resize', close) }
  }, [close])
  function run(work: () => void) { return () => { close(); work() } }
  async function copy() {
    const href = router.buildLocation({ to: '/p/$panel', params: { panel: id }, search: { scope: ctx.scope } }).href
    try { await navigator.clipboard.writeText(new URL(href, location.origin).href) } catch { /* Clipboard may be blocked; the link stays in the tab. */ }
  }
  const items: [string, () => void, boolean?][] = [
    [t('layouts.fullscreen'), run(() => fullscreen(id))],
    [t('layouts.right'), run(() => drop(id, id, 'right')), !splittable],
    [t('layouts.below'), run(() => drop(id, id, 'bottom')), !splittable],
    [t(maximized ? 'layouts.restore' : 'layouts.maximizeGroup'), run(() => toggle(id))],
    [t(pinned.includes(id) ? 'layouts.unpin' : 'layouts.pin'), run(() => pin(id))],
    [t('layouts.copyLink'), run(() => void copy())],
    [t('layouts.close', { name: label(id) }), run(() => remove(id))],
    [t('layouts.closeOthers'), run(() => removeMany(others)), !others.length],
    [t('layouts.closeRight'), run(() => removeMany(right)), !right.length],
  ]
  return createPortal(<div ref={ref} className={styles.menu} role="menu" aria-label={t('layouts.menu', { name: label(id) })}
    style={position} onKeyDown={(event) => {
      if (event.key === 'Escape' || event.key === 'Tab') { event.preventDefault(); close(); return }
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp' && event.key !== 'Home' && event.key !== 'End') return
      event.preventDefault()
      const list = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('[role=menuitem]:not(:disabled)')]
      const at = list.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? list.length - 1
        : (at + (event.key === 'ArrowDown' ? 1 : -1) + list.length) % list.length
      list[next]?.focus()
    }}>
    {items.map(([text, action, disabled], i) => <Fragment key={text}>
      {(i === 3 || i === 6) && <hr />}
      <button role="menuitem" disabled={disabled} onClick={action}>{text}</button>
    </Fragment>)}
  </div>, document.body)
}

// Pinned tabs come first; the stored order is kept otherwise so saved layouts stay unchanged.
function sorted(ids: string[], pinned: string[]) {
  return [...ids.filter((id) => pinned.includes(id)), ...ids.filter((id) => !pinned.includes(id))]
}

function Pane({ node, ctx, store, mobile, locked = false, screen = false }: Props & { node: Group; locked?: boolean; screen?: boolean }) {
  const { t } = useTranslation()
  const label = useLabel(ctx)
  const [edge, hint] = useState<Edge | null>(null)
  const [menu, setMenu] = useState<Menu | null>(null)
  const { open, drop, toggle, remove, maximized, tree, pinned, fullscreen } = useStore(store)
  const target = node.active
  const activeTab = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    activeTab.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [target])
  const canDrag = !mobile && !maximized && !locked && !screen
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
    drop(event.dataTransfer.getData(mime), anchor, where)
  }
  const menus = !mobile && !locked && !screen
  return <section className={styles.group} data-edge={edge ?? undefined} aria-label={label(target)}
    onDragOver={(event) => {
      if (accept(event)) { event.preventDefault(); event.dataTransfer.dropEffect = 'move'; hint(edgeAt(event)) }
    }}
    onDragLeave={(event) => {
      if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) hint(null)
    }}
    onDrop={(event) => place(event, target, edgeAt(event))}>
    <div className={styles.tabs}>
      <div className={styles.tabList} role="group" aria-label={t('layouts.tabs')}>
        {sorted(node.tabs, pinned).map((id) => <div key={id} ref={target === id ? activeTab : undefined} className={styles.tab}
          data-active={target === id} data-tab={id} data-pinned={pinned.includes(id) || undefined}
          draggable={canDrag} onDragStart={(event) => start(event, id)} onDragEnd={() => hint(null)}
          onDragOver={(event) => { if (accept(event)) { event.stopPropagation(); event.preventDefault(); hint('center') } }}
          onDrop={(event) => place(event, id, 'center')}
          onContextMenu={(event) => { if (!menus) return; event.preventDefault(); setMenu({ id, x: event.clientX, y: event.clientY }) }}>
          <button aria-pressed={target === id} className={styles.tabText} title={label(id)}
            aria-haspopup={menus ? 'menu' : undefined} aria-keyshortcuts={menus ? 'Shift+F10' : undefined}
            onClick={() => open(id)} onDoubleClick={() => { if (!mobile && !locked && !screen) toggle(id) }}
            onKeyDown={(event) => {
              if (!menus || !(event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))) return
              event.preventDefault()
              const rect = event.currentTarget.getBoundingClientRect()
              setMenu({ id, x: rect.left, y: rect.bottom + 2 })
            }}>
            <PanelIcon id={id} /><span>{label(id)}</span>
          </button>
          <Link className={styles.detach} to="/p/$panel" params={{ panel: id }} search={{ scope: ctx.scope }} target="_blank" rel="noopener noreferrer"
            aria-label={t('layouts.detach', { name: label(id) })} title={t('layouts.link')}>
            <ArrowUpRight size={13} />
          </Link>
          {pinned.includes(id) ? <span className={styles.pinmark} role="img" aria-label={t('layouts.pinned')} title={t('layouts.pinned')}><Pin size={12} /></span>
            : !mobile && !locked && !screen && <button className={styles.close} aria-label={t('layouts.close', { name: label(id) })} onClick={() => remove(id)}>
              <X size={12} />
            </button>}
        </div>)}
      </div>
      <div className={styles.tools}>
        {canDrag && (splittable || siblings.length > 0) && <label className={styles.arrange} title={t('layouts.arrange')}>
          <MoreHorizontal size={15} />
          <select aria-label={t('layouts.arrange')} value="" onChange={(event) => {
            const value = event.target.value
            const direction = directions.find((dir) => dir === value)
            if (direction) drop(target, target, direction)
            else if (value) drop(target, value, 'center')
          }}>
            <option value="" disabled>{t('layouts.arrange')}</option>
            {splittable && directions.map((dir) => <option key={dir} value={dir}>{t('layouts.' + (dir === 'bottom' ? 'below' : dir))}</option>)}
            {siblings.map((item) => <option key={item.active} value={item.active}>
              {t('layouts.join', { name: label(item.active) })}
            </option>)}
          </select>
        </label>}
        {screen ? <button aria-label={t('layouts.exitFullscreen')} title={t('layouts.exitFullscreen')} onClick={() => fullscreen()}><Shrink size={14} /></button>
          : !mobile && !locked && <>
            <button aria-label={t('layouts.fullscreen')} title={t('layouts.fullscreen')} onClick={() => fullscreen(target)}><Expand size={14} /></button>
            <button aria-label={t(maximized ? 'layouts.restore' : 'layouts.maximize')} title={t(maximized ? 'layouts.restore' : 'layouts.maximize')}
              onClick={() => toggle(target)}>{maximized ? <Minimize2 size={14} /> : <Maximize2 size={14} />}</button>
          </>}
      </div>
    </div>
    <Panel key={target} id={target} ctx={ctx} open={(id) => open(id, target)} />
    {menu && <TabMenu menu={menu} ctx={ctx} store={store} node={node} close={() => setMenu(null)} />}
  </section>
}

function Branch({ tree, view, ...props }: Props & { tree: Tree; view: Tree }) {
  if (view.type === 'group') return <Pane node={view} {...props} />
  if (tree.type === 'group') return <Pane node={tree} {...props} />
  const tracks = 'minmax(0,' + tree.sizes[0] + 'fr) 6px minmax(0,' + tree.sizes[1] + 'fr)'
  return <div className={styles.split} data-dir={tree.dir}
    style={tree.dir === 'row' ? { gridTemplateColumns: tracks } : { gridTemplateRows: tracks }}>
    <Branch tree={tree.children[0]} view={view.children[0]} {...props} />
    <Divider node={tree} store={props.store} />
    <Branch tree={tree.children[1]} view={view.children[1]} {...props} />
  </div>
}

export function Grid({ store, ctx, mobile, add }: Props & { add: () => void }) {
  const { t } = useTranslation()
  const area = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  const { tree, focus, maximized, placement, full: screen, fullscreen } = useStore(store)
  useEffect(() => {
    if (!screen) return
    function leave(event: KeyboardEvent) {
      if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('[role=dialog], [role=alertdialog], [role=menu]')) fullscreen()
    }
    addEventListener('keydown', leave)
    return () => removeEventListener('keydown', leave)
  }, [screen, fullscreen])
  useLayoutEffect(() => {
    const element = area.current
    if (!element) return
    setWidth(element.clientWidth)
    const observer = new ResizeObserver(([entry]) => { if (entry) setWidth(entry.contentRect.width) })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const shown = !mobile && screen && containing(tree, screen) ? screen : undefined
  const full = !mobile && maximized ? containing(tree, maximized) : undefined
  const chat = !shown && full && !full.active.startsWith('chat:') && placement !== 'hidden'
    ? tabs(tree).find((id) => id.startsWith('chat:') && !full.tabs.includes(id)) : undefined
  const position = placement === 'side' && width < 726 ? 'bottom' : placement
  const props = { store, ctx, mobile }
  return <div className={styles.area} ref={area} data-place={chat ? position : undefined}>
    {shown ? <div className={styles.fullscreen}><Pane {...props} screen node={{ type: 'group', active: shown, tabs: [shown] }} /></div>
      : full ? <Pane {...props} node={full} /> : tree
      ? <Branch {...props} tree={tree} view={fit(tree, width, focus, mobile)} />
      : <div className={styles.center}><button className={styles.primary} onClick={add}>{t('layouts.add')}</button></div>}
    {chat && <div className={styles.companion}><Pane {...props} locked node={{ type: 'group', active: chat, tabs: [chat] }} /></div>}
  </div>
}
