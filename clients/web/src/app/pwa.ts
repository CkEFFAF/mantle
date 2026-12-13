import { useSyncExternalStore } from 'react'
import { isMobile } from '../ui/mobile'

type InstallPrompt = Event & { prompt: () => Promise<unknown> }
type State = 'manual' | 'insecure' | 'ready' | 'pending' | 'installed' | 'failed'
let status: State = 'manual'
let offer: InstallPrompt | undefined
let started = false
const listeners = new Set<() => void>()

function update(value: State) {
  status = value
  for (const changed of listeners) changed()
}

function subscribe(changed: () => void) {
  listeners.add(changed)
  return () => listeners.delete(changed)
}

export function useInstallStatus() {
  return useSyncExternalStore(subscribe, () => status)
}

export async function requestInstall() {
  const prompt = offer
  if (!prompt) return
  offer = undefined
  update('pending')
  try {
    await prompt.prompt()
    if (status === 'pending') update('manual')
  } catch {
    if (status === 'pending') update('failed')
  }
}

// Document-scoped, including StrictMode remounts and sign out. No user or session data.
export function preparePwa() {
  if (started) return
  started = true
  if (!window.isSecureContext) return update('insecure')
  const standalone = window.matchMedia('(display-mode: standalone)')
  function installed() {
    offer = undefined
    update('installed')
  }
  if (standalone.matches || (navigator as Navigator & { standalone?: boolean }).standalone) installed()
  window.addEventListener('appinstalled', installed)
  window.addEventListener('beforeinstallprompt', (event) => {
    if (status === 'installed' || !('prompt' in event) || typeof event.prompt !== 'function') return
    if (isMobile()) event.preventDefault()
    offer = event as InstallPrompt
    update('ready')
  })

  for (const [rel, href] of [['manifest', '/manifest.webmanifest'], ['icon', '/mantle.svg'],
    ['apple-touch-icon', '/mantle-192.png']] as const) {
    const link = document.createElement('link')
    link.rel = rel
    link.href = href
    document.head.append(link)
  }
  if (import.meta.env.PROD && 'serviceWorker' in navigator) {
    void navigator.serviceWorker.register('/sw.js', { scope: '/', updateViaCache: 'none' })
      .catch(() => { /* The online application remains usable without a worker. */ })
  }
}
