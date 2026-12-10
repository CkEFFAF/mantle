import { useTranslation } from 'react-i18next'
import styles from './experiments.module.css'

export type View = { smoothing: number; log: boolean; filter: string }
export const initialView: View = { smoothing: 0, log: false, filter: '' }

export function ChartControls({ view, onChange }: { view: View; onChange: (view: View) => void }) {
  const { t } = useTranslation()
  return <div className={styles.toolbar}>
    <label>{t('experiments.filterKeys')}<input type="search" value={view.filter}
      onChange={(event) => onChange({ ...view, filter: event.target.value })} /></label>
    <label>{t('experiments.smoothing')} {view.smoothing.toFixed(2)}<input type="range" min={0} max={0.99} step={0.01}
      value={view.smoothing} onChange={(event) => onChange({ ...view, smoothing: Number(event.target.value) })} /></label>
    <label className={styles.inline}><input type="checkbox" checked={view.log}
      onChange={(event) => onChange({ ...view, log: event.target.checked })} />{t('experiments.logScale')}</label>
  </div>
}

export function matches(key: string, filter: string): boolean {
  const wanted = filter.trim().toLowerCase()
  return wanted === '' || key.toLowerCase().includes(wanted)
}
