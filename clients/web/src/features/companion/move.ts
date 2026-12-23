import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { useMobile } from '../../ui/mobile'
import { contain, floatingBox, limits, position, remember } from './state'
import type { Point, useCompanion } from './state'

type Controller = ReturnType<typeof useCompanion>

function readFrame(composer?: Element | null) {
  const viewport = window.visualViewport
  const height = viewport ? Math.min(innerHeight, viewport.height + viewport.offsetTop) : innerHeight
  const tabs = document.querySelector('[data-mobile-tabs]')?.getBoundingClientRect()
  const input = composer?.getBoundingClientRect()
  const inputTop = input?.height && input.bottom > 0 ? input.top : height
  const safeBottom = Math.min(height, tabs?.height ? tabs.top : height, inputTop)
  return { width: innerWidth, height, bottom: Math.max(0, height - safeBottom) }
}

export function useMove(controller: Controller, docked: boolean) {
  const { prefs, update, target, open, close } = controller
  const mobile = useMobile()
  const container = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const floating = useRef<HTMLDivElement>(null)
  const drag = useRef<{ pointer: number; start: Point; origin: Point; lastX: number; time: number } | null>(null)
  const moved = useRef(false)
  const swingTimer = useRef<number | undefined>(undefined)
  const [live, setLive] = useState<Point>()
  const [frame, resize] = useState(() => readFrame())
  const box = limits(frame.width, frame.height, mobile, frame.bottom)
  const device = mobile ? 'phone' : 'desktop'
  const [inset, setInset] = useState(0)
  useLayoutEffect(() => {
    if (!docked || !container.current) return
    const side = container.current.closest('[data-studio]')?.querySelector<HTMLElement>('[data-chat-side]')
    if (!side) return
    const measure = () => {
      const rect = side.getBoundingClientRect()
      setInset(rect.width && rect.height ? Math.max(0, innerWidth - rect.left) : 0)
    }
    measure()
    const observe = new ResizeObserver(measure)
    observe.observe(side)
    return () => observe.disconnect()
  }, [docked])
  const p = live ? contain(live, box) : position(prefs[device], box, docked ? inset : 0, mobile)
  const reset = () => update({ [device]: undefined })
  useLayoutEffect(() => {
    let composer: Element | null = null
    const fit = () => {
      const next = readFrame(composer)
      resize(old => old.width === next.width && old.height === next.height && old.bottom === next.bottom ? old : next)
    }
    const viewport = window.visualViewport
    const tabs = document.querySelector('[data-mobile-tabs]')
    const observer = new ResizeObserver(fit)
    if (tabs) observer.observe(tabs)
    const workspace = mobile ? document.querySelector('[data-mantle-workspace]') : null
    const watchComposer = () => {
      const next = workspace?.querySelector('[data-chat-composer]') ?? null
      if (composer === next) return
      if (composer) observer.unobserve(composer)
      if (next) observer.observe(next)
      composer = next
      fit()
    }
    const watch = workspace ? new MutationObserver(watchComposer) : undefined
    if (workspace) watch?.observe(workspace, { subtree: true, childList: true })
    watchComposer()
    fit()
    window.addEventListener('resize', fit)
    if (workspace) window.addEventListener('scroll', fit, true)
    viewport?.addEventListener('resize', fit)
    viewport?.addEventListener('scroll', fit)
    return () => {
      observer.disconnect()
      watch?.disconnect()
      window.clearTimeout(swingTimer.current)
      window.removeEventListener('resize', fit)
      window.removeEventListener('scroll', fit, true)
      viewport?.removeEventListener('resize', fit)
      viewport?.removeEventListener('scroll', fit)
    }
  }, [mobile])

  // The popover can switch sides as content expands or the window resizes.
  useLayoutEffect(() => {
    const node = floating.current
    if (!node) return
    function place(el: HTMLDivElement) {
      el.style.setProperty('--pet-panel-room', Math.max(0, frame.height - frame.bottom - 32) + 'px')
      const placement = floatingBox(p, box, el.offsetWidth, el.offsetHeight)
      const { top } = placement
      let left = placement.left
      // The one-item approval preview leaves the other four orbit buttons reachable.
      if (box.width >= 1160 && el.querySelector('[data-quick=approvals]') && container.current?.querySelector('[data-bubbles]')) {
        const center = Math.max(88, Math.min(p.x + box.size / 2, box.width - 88))
        left = center > box.width / 2 ? center - 164 - el.offsetWidth : center + 164
      }
      el.style.left = left + 'px'
      el.style.top = top + 'px'
      el.dataset.side = left >= p.x + box.size ? 'right' : left + el.offsetWidth <= p.x ? 'left' : 'above'
    }
    place(node)
    const observer = new ResizeObserver(() => place(node))
    observer.observe(node)
    return () => observer.disconnect()
  })

  useEffect(() => {
    if (!target) return
    function outside(event: Event) {
      if (event.target instanceof Element && event.target.closest('[data-step-up]')) return
      if (event.target instanceof Node && !container.current?.contains(event.target)) close()
    }
    function escape(event: globalThis.KeyboardEvent) {
      if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('[data-step-up]')) {
        event.preventDefault()
        close()
        button.current?.focus({ preventScroll: true })
      }
    }
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('keydown', escape)
    }
  }, [target, close])

  function start(event: PointerEvent<HTMLButtonElement>) {
    if (event.button !== 0 || !event.isPrimary || drag.current) return
    moved.current = false
    drag.current = { pointer: event.pointerId, start: { x: event.clientX, y: event.clientY }, origin: p,
      lastX: event.clientX, time: event.timeStamp }
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  function motion(event: PointerEvent<HTMLButtonElement>) {
    const state = drag.current
    if (state?.pointer !== event.pointerId) return
    const dx = event.clientX - state.start.x
    const dy = event.clientY - state.start.y
    if (!moved.current && Math.hypot(dx, dy) < 5) return
    // The body trails the pointer and settles if the user holds it still.
    const vx = (event.clientX - state.lastX) / Math.max(8, event.timeStamp - state.time)
    state.lastX = event.clientX
    state.time = event.timeStamp
    event.currentTarget.style.setProperty('--swing', Math.max(-10, Math.min(10, vx * 8)) + 'deg')
    window.clearTimeout(swingTimer.current)
    swingTimer.current = window.setTimeout(() => button.current?.style.setProperty('--swing', '0deg'), 120)
    moved.current = true
    const next = contain({ x: state.origin.x + dx, y: state.origin.y + dy }, box)
    setLive(next)
    return next
  }
  function cancel(event: PointerEvent<HTMLButtonElement>) {
    if (drag.current?.pointer === event.pointerId) {
      drag.current = null
      window.clearTimeout(swingTimer.current)
      event.currentTarget.style.removeProperty('--swing')
      setLive(undefined)
    }
  }
  function finish(event: PointerEvent<HTMLButtonElement>) {
    const next = motion(event)
    if (next) update({ [device]: remember(next, box) })
    cancel(event)
  }
  function key(event: KeyboardEvent<HTMLButtonElement>) {
    const step = event.shiftKey ? 60 : 16
    const offset: Record<string, Point> = {
      ArrowUp: { x: 0, y: -step }, ArrowDown: { x: 0, y: step },
      ArrowLeft: { x: -step, y: 0 }, ArrowRight: { x: step, y: 0 },
    }
    const delta = offset[event.key]
    if (event.key === 'Home') { event.preventDefault(); reset() }
    if (!delta || event.altKey || event.ctrlKey || event.metaKey) return
    event.preventDefault()
    update({ [device]: remember({ x: p.x + delta.x, y: p.y + delta.y }, box) })
  }
  return {
    container, button, floating, reset, moving: !!live, mobile, custom: !!prefs[device],
    style: { left: p.x, top: p.y, width: box.size, height: box.size },
    handlers: {
      onPointerDown: start, onPointerMove: motion, onPointerUp: finish,
      onPointerCancel: cancel, onLostPointerCapture: cancel, onKeyDown: key,
      onClick(event: { detail: number }) {
        if (!moved.current || event.detail === 0) { if (target) close(); else open() }
        moved.current = false
      },
    },
  }
}
