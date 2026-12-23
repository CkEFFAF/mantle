import { ArrowUpRight, ChevronRight, Columns2, Copy, Maximize2, MoveRight, Pin, PinOff, Rows2, Square, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useStore } from 'zustand'
import { useDesk } from '../surfaces/desk'
import { useWorkbench } from '../workbench/layout'
import type { Workspace } from './data'
import { canAdd } from './data'
import { allowed, options, PanelIcon, useLabel } from './panels'
import type { Context } from './panels'
import { containing, groups } from './tree'
import styles from './dock.module.css'

export type MenuTarget = {
  id: string
  x: number
  y: number
  href: string
  trigger: HTMLElement
  pick?: 'right' | 'bottom'
}
export type ChangeLayout = (change: () => void) => void

export function TabMenu({ target, close, store, ctx, change, fullscreen }: {
  target: MenuTarget; close: () => void; store: Workspace; ctx: Context; change: ChangeLayout
  fullscreen: (id: string, trigger: HTMLElement) => void
}) {
  const { id, x, y, trigger, href } = target
  const zh = useTranslation().i18n.language.startsWith('zh')
  const label = useLabel(ctx)
  const { tree, open, drop, pin, pinned, closeOthers, maximized, toggle } = useStore(store)
  const { openNew, changeDraft } = useWorkbench()
  const desk = useDesk()
  const [pick, choose] = useState<'right' | 'bottom' | 'move' | undefined>(target.pick)
  const menu = useRef<HTMLDivElement>(null)
  const source = containing(tree, id)
  const others = groups(tree).filter(item => item !== source)
  const split = !maximized && groups(tree).length < 6
  const fixed = pinned.includes(id)
  const items = pick === 'move' ? others.map(group => group.active)
    : options(ctx).filter(key => !containing(tree, key) && canAdd(tree, key))
  function dismiss() {
    close()
    if (trigger.isConnected) trigger.focus({ preventScroll: true })
  }
  useLayoutEffect(() => {
    const node = menu.current
    if (!node) return
    const position = () => {
      node.style.left = Math.max(6, Math.min(x, innerWidth - node.offsetWidth - 6)) + 'px'
      node.style.top = Math.max(6, Math.min(y, innerHeight - node.offsetHeight - 6)) + 'px'
    }
    const outside = (event: Event) => {
      if (event.target instanceof Node && !node.contains(event.target)) close()
    }
    position()
    node.querySelector<HTMLElement>('[role=menuitem]:not(:disabled)')?.focus({ preventScroll: true })
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('focusin', outside, true)
    window.addEventListener('resize', position)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('focusin', outside, true)
      window.removeEventListener('resize', position)
    }
  }, [close, x, y, pick])
  if (!source) return null
  function arrange(edge: 'right' | 'bottom') {
    if (source?.tabs.length === 1) { choose(edge); return }
    change(() => drop(id, id, edge))
    dismiss()
  }
  function moveTo(anchor: string) {
    change(() => {
      if (pick === 'right' || pick === 'bottom') {
        open(anchor, id)
        drop(anchor, id, pick)
      } else drop(id, anchor, 'center')
    })
    dismiss()
  }
  function quote() {
    const text = id === 'library' && ctx.space === 'research' && desk.paper
      ? ['《' + desk.paper.name + '》 · p.' + desk.page, desk.note.trim()].filter(Boolean).join('\n')
      : '「' + label(id) + '」 ' + href
    dismiss()
    if (ctx.space === 'daily' || ctx.space === 'research') {
      desk.quote(text)
      open('documents', id)
      return
    }
    const chat = !ctx.bot && desk.active
    if (!chat) { openNew(undefined, ctx.bot ? undefined : ctx.scope, text); return }
    changeDraft(chat.id, draft => ({ ...draft, text: [draft.text, text].filter(Boolean).join('\n'), key: undefined }))
    open('chat:' + chat.id, id)
  }
  return createPortal(<div ref={menu} className={styles.menu} role="menu" aria-label={label(id)}
    onContextMenu={e => e.preventDefault()}
    onKeyDown={event => {
      const key = event.key
      if (key === 'Escape' || key === 'ArrowLeft') {
        event.preventDefault()
        event.stopPropagation()
        if (pick) choose(undefined)
        else dismiss()
        return
      }
      if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(key)) return
      event.preventDefault()
      const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[role=menuitem]:not(:disabled)'))
      const index = buttons.indexOf(event.target as HTMLElement)
      const next = key === 'Home' ? 0 : key === 'End' ? buttons.length - 1 : index + (key === 'ArrowUp' ? -1 : 1)
      buttons[(next + buttons.length) % buttons.length]?.focus()
    }}>
    {pick ? <>
      <button role="menuitem" onClick={() => choose(undefined)}>‹ {pick === 'move'
        ? zh ? '移到哪一栏' : 'Move to group' : zh ? '选择并排打开的视图' : 'Open alongside'}</button>
      <hr />
      {items.map(key => <button role="menuitem" key={key} onClick={() => moveTo(key)}>
        <PanelIcon id={key} ctx={ctx} /><span>{label(key)}</span>
      </button>)}
      {!items.length && <small>{zh ? '没有更多可用视图' : 'No other views available'}</small>}
    </> : <>
      <button role="menuitem" onClick={() => { close(); fullscreen(id, trigger) }}>
        <Maximize2 />{zh ? '全屏打开' : 'Open fullscreen'}<kbd>Esc</kbd>
      </button>
      <button role="menuitem" onClick={() => { toggle(id); dismiss() }}>
        <Square />{maximized ? zh ? '还原分组' : 'Restore group' : zh ? '最大化分组' : 'Maximize group'}
      </button>
      <hr />
      <button role="menuitem" disabled={!split} onClick={() => arrange('right')}>
        <Columns2 />{zh ? '向右拆分' : 'Split right'}<kbd>Ctrl ＼</kbd>
      </button>
      <button role="menuitem" disabled={!split} onClick={() => arrange('bottom')}>
        <Rows2 />{zh ? '向下拆分' : 'Split down'}
      </button>
      <button role="menuitem" disabled={!!maximized || !others.length}
        onClick={() => others.length === 1 && others[0] ? moveTo(others[0].active) : choose('move')}>
        <MoveRight />{zh ? '移到另一栏' : 'Move to another group'}{others.length > 1 && <ChevronRight />}
      </button>
      <a href={href} target="_blank" rel="noopener noreferrer" role="menuitem" onClick={dismiss}>
        <ArrowUpRight />{zh ? '在新窗口打开' : 'Open in new window'}
      </a>
      <hr />
      <button role="menuitem" onClick={() => { pin(id); dismiss() }}>{fixed ? <PinOff /> : <Pin />}
        {fixed ? zh ? '取消固定' : 'Unpin tab' : zh ? '固定标签' : 'Pin tab'}</button>
      <button role="menuitem" disabled={!source.tabs.some(tab => tab !== id && !pinned.includes(tab))}
        onClick={() => { change(() => closeOthers(id)); dismiss() }}><X />{zh ? '关闭其他标签' : 'Close other tabs'}</button>
      <button role="menuitem" disabled={!allowed(ctx, id) || !canAdd(tree, 'documents')} onClick={quote}>
        <Copy />{zh ? '复制引用到群聊' : 'Quote in group chat'}
      </button>
    </>}
  </div>, document.body)
}
