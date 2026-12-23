import { Monitor, Moon, Sun } from 'lucide-react'
import { useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import styles from './theme.module.css'

const preference = 'mantle:appearance'
const icons = { system: Monitor, light: Sun, dark: Moon }
type Theme = keyof typeof icons

function current(): Theme {
  const value = document.documentElement.dataset.appearance
  return value === 'light' || value === 'dark' ? value : 'system'
}

function apply(value: string | null) {
  document.documentElement.dataset.appearance = value === 'dark' || value === 'light' ? value : 'system'
  window.dispatchEvent(new Event(preference))
}

export function initializeTheme() {
  try { apply(localStorage.getItem(preference)) } catch { apply(null) }
}

function subscribe(notify: () => void) {
  function changed(event: StorageEvent) {
    if (event.key === preference || event.key === null) initializeTheme()
  }
  window.addEventListener(preference, notify)
  window.addEventListener('storage', changed)
  return () => {
    window.removeEventListener(preference, notify)
    window.removeEventListener('storage', changed)
  }
}

export function Appearance() {
  const { t } = useTranslation()
  const theme = useSyncExternalStore(subscribe, current)
  const Icon = icons[theme]
  return <label className={styles.theme} title={t('start.appearance') + ' · ' + t('start.' + theme)}>
    <Icon size={17} aria-hidden />
    <select aria-label={t('start.appearance')} value={theme} onChange={event => {
      const value = event.currentTarget.value
      apply(value)
      try { localStorage.setItem(preference, value) } catch { /* Keep the in-memory choice. */ }
    }}>
      <option value="system">{t('start.system')}</option>
      <option value="light">{t('start.light')}</option>
      <option value="dark">{t('start.dark')}</option>
    </select>
  </label>
}
