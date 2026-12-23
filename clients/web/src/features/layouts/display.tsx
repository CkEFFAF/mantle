import { Maximize, Minimize } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import type { Workspace } from './data'
import styles from './layouts.module.css'

const appQuery = '(display-mode: standalone), (display-mode: window-controls-overlay)'
const isApp = () => window.matchMedia(appQuery).matches || (navigator as Navigator & { standalone?: boolean }).standalone === true
const isFullscreen = () => document.fullscreenElement === document.documentElement
let windowedTrigger: HTMLButtonElement | undefined
const windowedListeners = new Set<() => void>()
const isWindowed = () => windowedTrigger !== undefined

function subscribeWindowed(notify: () => void) {
  windowedListeners.add(notify)
  return () => { windowedListeners.delete(notify) }
}

function setWindowed(trigger?: HTMLButtonElement) {
  if (windowedTrigger === trigger) return
  windowedTrigger = trigger
  for (const notify of windowedListeners) notify()
}

function exitWindowed() {
  const trigger = windowedTrigger
  if (!trigger) return false
  setWindowed()
  requestAnimationFrame(() => {
    const entry = trigger.isConnected && trigger.getClientRects().length ? trigger
      : Array.from(document.querySelectorAll<HTMLButtonElement>('[data-workspace-fullscreen]'))
        .find(button => button.getClientRects().length > 0)
    entry?.focus({ preventScroll: true })
  })
  return true
}

function subscribeApp(notify: () => void) {
  const query = window.matchMedia(appQuery)
  query.addEventListener('change', notify)
  return () => query.removeEventListener('change', notify)
}

function subscribeFullscreen(notify: () => void) {
  document.addEventListener('fullscreenchange', notify)
  return () => document.removeEventListener('fullscreenchange', notify)
}

export function exitWorkspaceFullscreen() {
  if (!isFullscreen()) return false
  void document.exitFullscreen().catch(() => { /* The visible exit control remains available. */ })
  return true
}

export function workspaceDialogIsOpen() {
  const dialogs = document.querySelectorAll('[role=dialog]:not([data-tab-fullscreen]), [role=alertdialog], [role=menu], dialog[open], [popover]')
  return Array.from(dialogs).some(element => !element.closest('[inert]') && element.getClientRects().length > 0
    && getComputedStyle(element).visibility === 'visible')
}

export function restoreWorkspaceView(store?: Workspace) {
  if (document.fullscreenElement) return exitWorkspaceFullscreen()
  if (exitWindowed()) return true
  const state = store?.getState()
  if (state?.fullscreenTab) { state.showFullscreenTab(); return true }
  if (state?.maximized) { state.toggle(state.maximized); return true }
  return false
}

export function useWorkspaceDisplay(title: string) {
  const app = useSyncExternalStore(subscribeApp, isApp)
  const fullscreen = useSyncExternalStore(subscribeFullscreen, isFullscreen)
  const windowed = useSyncExternalStore(subscribeWindowed, isWindowed)
  useEffect(() => { if (fullscreen) setWindowed() }, [fullscreen])
  useEffect(() => {
    if (!app) return
    const previous = document.title
    document.title = title + ' · Mantle'
    return () => { document.title = previous }
  }, [app, title])
  useEffect(() => {
    function escape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing ||
        workspaceDialogIsOpen()) return
      if (restoreWorkspaceView()) event.preventDefault()
    }
    window.addEventListener('keydown', escape)
    return () => {
      window.removeEventListener('keydown', escape)
      setWindowed()
    }
  }, [])
  return { app, fullscreen, windowed }
}

export function WindowedWorkspaceBar() {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const bar = useRef<HTMLElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => {
    const header = bar.current
    const shell = header?.parentElement
    if (!header || !shell) return
    const resize = () => shell.style.setProperty('--windowed-bar-height', header.offsetHeight + 'px')
    resize()
    button.current?.focus({ preventScroll: true })
    const observer = new ResizeObserver(resize)
    observer.observe(header)
    return () => { observer.disconnect(); shell.style.removeProperty('--windowed-bar-height') }
  }, [])
  return <header ref={bar} className={styles.windowedBar} data-windowed-bar>
    <div role="status"><strong>{zh ? '窗口内铺满' : 'Fill window'}</strong>
      <span>{zh ? '浏览器未允许系统全屏。' : 'The browser did not allow system fullscreen.'}</span></div>
    <button ref={button} type="button" aria-keyshortcuts="Escape" onClick={exitWindowed}>
      <Minimize size={16} />{zh ? '退出窗口内铺满' : 'Exit fill window'}<kbd aria-hidden="true">Esc</kbd>
    </button>
  </header>
}

export function WorkspaceFullscreenButton() {
  const zh = useTranslation().i18n.language.startsWith('zh')
  const fullscreen = useSyncExternalStore(subscribeFullscreen, isFullscreen)
  const windowed = useSyncExternalStore(subscribeWindowed, isWindowed)
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  const label = fullscreen ? zh ? '退出工作面全屏' : 'Exit workspace fullscreen' : zh ? '全屏工作面' : 'Fullscreen workspace'
  async function toggle(trigger: HTMLButtonElement) {
    setPending(true)
    setFailed(false)
    const root = document.documentElement
    let refused = false
    const fallback = () => {
      if (refused) return
      refused = true
      document.removeEventListener('fullscreenerror', onError)
      setPending(false)
      if (trigger.isConnected) setWindowed(trigger)
    }
    const onError = (event: Event) => {
      if (event.target === root || event.target === document) fallback()
    }
    try {
      if (fullscreen) await document.exitFullscreen()
      else if (!document.fullscreenEnabled || typeof root.requestFullscreen !== 'function') fallback()
      else {
        document.addEventListener('fullscreenerror', onError)
        await root.requestFullscreen()
        if (!isFullscreen()) fallback()
      }
    } catch {
      if (fullscreen) setFailed(true)
      else fallback()
    } finally {
      document.removeEventListener('fullscreenerror', onError)
      setPending(false)
    }
  }
  return <div className={styles.displayControl} hidden={windowed}>
    <button type="button" disabled={pending} onClick={event => void toggle(event.currentTarget)}
      data-workspace-fullscreen aria-label={label} title={label}>
      {fullscreen ? <Minimize size={16} /> : <Maximize size={16} />}
    </button>
    {failed && <span className={styles.displayError} role="status">
      {zh ? '浏览器未能退出系统全屏。' : 'The browser could not exit system fullscreen.'}
    </span>}
  </div>
}
