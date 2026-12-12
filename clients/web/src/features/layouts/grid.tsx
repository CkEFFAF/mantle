import { Link } from '@tanstack/react-router'
import { ArrowUpRight, Maximize2, Minimize2, MoreHorizontal, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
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

function Pane({ node, ctx, store, mobile, locked = false }: Props & { node: Group; locked?: boolean }) {
  const { t } = useTranslation()
  const label = useLabel(ctx)
  const [edge, hint] = useState<Edge | null>(null)
  const { open, drop, toggle, remove, maximized, tree } = useStore(store)
  const target = node.active
  const activeTab = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    activeTab.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [target])
  const canDrag = !mobile && !maximized && !locked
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
        {node.tabs.map((id) => <div key={id} ref={target === id ? activeTab : undefined} className={styles.tab} data-active={target === id} data-tab={id}
          draggable={canDrag} onDragStart={(event) => start(event, id)} onDragEnd={() => hint(null)}
          onDragOver={(event) => { if (accept(event)) { event.stopPropagation(); event.preventDefault(); hint('center') } }}
          onDrop={(event) => place(event, id, 'center')}>
          <button aria-pressed={target === id} className={styles.tabText} title={label(id)}
            onClick={() => open(id)} onDoubleClick={() => { if (!mobile && !locked) toggle(id) }}>
            <PanelIcon id={id} /><span>{label(id)}</span>
          </button>
          <Link to="/p/$panel" params={{ panel: id }} search={{ scope: ctx.scope }} target="_blank" rel="noopener noreferrer"
            aria-label={t('layouts.detach', { name: label(id) })} title={t('layouts.link')}>
            <ArrowUpRight size={14} />
          </Link>
          {!mobile && !locked && <button aria-label={t('layouts.close', { name: label(id) })} onClick={() => remove(id)}>
            <X size={13} />
          </button>}
        </div>)}
      </div>
      {canDrag && (splittable || siblings.length > 0) && <label className={styles.arrange} title={t('layouts.arrange')}>
        <MoreHorizontal size={17} />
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
      {!mobile && !locked && <button aria-label={t(maximized ? 'layouts.restore' : 'layouts.maximize')}
        onClick={() => toggle(target)}>{maximized ? <Minimize2 size={15} /> : <Maximize2 size={15} />}</button>}
    </div>
    <Panel key={target} id={target} ctx={ctx} open={(id) => open(id, target)} />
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
  const { tree, focus, maximized, placement } = useStore(store)
  useLayoutEffect(() => {
    const element = area.current
    if (!element) return
    setWidth(element.clientWidth)
    const observer = new ResizeObserver(([entry]) => { if (entry) setWidth(entry.contentRect.width) })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const full = !mobile && maximized ? containing(tree, maximized) : undefined
  const chat = full && !full.active.startsWith('chat:') && placement !== 'hidden'
    ? tabs(tree).find((id) => id.startsWith('chat:') && !full.tabs.includes(id)) : undefined
  const position = placement === 'side' && width < 726 ? 'bottom' : placement
  const props = { store, ctx, mobile }
  return <div className={styles.area} ref={area} data-place={chat ? position : undefined}>
    {full ? <Pane {...props} node={full} /> : tree
      ? <Branch {...props} tree={tree} view={fit(tree, width, focus, mobile)} />
      : <div className={styles.center}><button className={styles.primary} onClick={add}>{t('layouts.add')}</button></div>}
    {chat && <div className={styles.companion}><Pane {...props} locked node={{ type: 'group', active: chat, tabs: [chat] }} /></div>}
  </div>
}
