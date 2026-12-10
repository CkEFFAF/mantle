import { useQueries } from '@tanstack/react-query'
import { Link, getRouteApi } from '@tanstack/react-router'
import { ArrowLeft } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import work from '../workbench/workbench.module.css'
import { MAX_SERIES, MetricChart } from './chart'
import { compact, groupKeys } from './chart-math'
import type { Series } from './chart-math'
import { ChartControls, initialView, matches } from './controls'
import { StatusBadge } from './page'
import { experimentQuery, keysQuery, seriesQuery } from './queries'
import styles from './experiments.module.css'

const route = getRouteApi('/workspace/m2/experiments/compare/$ids')
const MAX_KEYS = 20

function show(value: unknown): string {
  if (value === undefined) return '—'
  return typeof value === 'number' ? compact(value) : JSON.stringify(value)
}

export function ComparePage() {
  const { t } = useTranslation()
  const params: Record<string, unknown> = route.useParams()
  const raw = typeof params.ids === 'string' ? params.ids : ''
  const { profile } = useViewer()
  const [view, setView] = useState(initialView)
  const [differences, setDifferences] = useState(true)
  const ids: string[] = [...new Set(raw.split(',').filter((id: string) => /^[0-9a-f-]{36}$/i.test(id)))].slice(0, MAX_SERIES)
  const experiments = useQueries({ queries: ids.map((id) => experimentQuery(profile.user_id, id)) })
  const loaded = experiments.flatMap((result) => result.data ? [result.data] : [])
  const live = loaded.some((entry) => entry.status === 'running')
  const keys = useQueries({ queries: ids.map((id) => keysQuery(profile.user_id, id, live)) })
  const allKeys = [...new Set(keys.flatMap((result) => result.data?.map((entry) => entry.key) ?? []))]
    .sort().filter((key) => matches(key, view.filter)).slice(0, MAX_KEYS)
  const series = useQueries({ queries: ids.map((id) => seriesQuery(profile.user_id, id, allKeys, live)) })
  const records = ids.map((_, index) => experiments[index]?.data)
  const label = (index: number) => records[index]?.name ?? (ids[index] ?? '').slice(0, 8)

  function seriesFor(key: string): Series[] {
    return ids.flatMap((id, index) => {
      const found = series[index]?.data?.find((entry) => entry.key === key)
      return found ? [{ id, label: label(index), steps: found.steps, values: found.values, slot: index + 1 }] : []
    })
  }

  const configKeys = [...new Set(loaded.flatMap((entry) => Object.keys(entry.config)))].sort()
  const differing = (key: string) => new Set(loaded.map((entry) => JSON.stringify(entry.config[key]))).size > 1
  const rows = configKeys.filter((key) => !differences || differing(key))
  const summaryKeys = [...new Set(loaded.flatMap((entry) => Object.keys(entry.summary)))]
    .filter((key) => !key.startsWith('_')).sort()

  return <div className={`${work.page} ${styles.root}`}>
    <Link to="/experiments" className={styles.linkButton}><ArrowLeft size={14} /> {t('experiments.back')}</Link>
    <section className={work.panel}>
      <header className={work.panelHeader}>
        <h1>{t('experiments.compareTitle')}</h1>
        {live && <span className={shared.meta}>{t('experiments.live')}</span>}
      </header>
      <div className={work.panelBody} style={{ display: 'grid', gap: 'var(--space-3)' }}>
        {experiments.map((result, index) => result.isError && <QueryStatus key={ids[index]} {...result} />)}
        <div className={styles.tableWrap}><table className={`${styles.table} ${styles.diff}`}>
          <thead><tr>
            <th />
            {ids.map((id, index) => <th key={id}>
              <span className={styles.legend} style={{ margin: 0 }}>
                <span className={styles.swatch} data-slot={index + 1} aria-hidden="true" />
                <Link to="/experiments/$experimentId" params={{ experimentId: id }}>{label(index)}</Link>
              </span>
            </th>)}
          </tr></thead>
          <tbody>
            <tr><th scope="row">{t('experiments.status')}</th>{records.map((found, index) => <td key={ids[index]}>
              {found ? <StatusBadge status={found.status} /> : '—'}</td>)}</tr>
            <tr><th scope="row">{t('experiments.project')}</th>{ids.map((id, index) => <td key={id}>
              {records[index]?.project ?? '—'}</td>)}</tr>
            {summaryKeys.map((key) => <tr key={`s:${key}`}><th scope="row">{key}</th>
              {ids.map((id, index) => <td key={id} className={styles.numeric}>{show(records[index]?.summary[key])}</td>)}
            </tr>)}
          </tbody>
        </table></div>
        <div>
          <div className={styles.toolbar}>
            <h2 className={styles.chartTitle}>{t('experiments.config')}</h2>
            <label className={styles.inline}><input type="checkbox" checked={differences}
              onChange={(event) => setDifferences(event.target.checked)} />{t('experiments.onlyDifferences')}</label>
          </div>
          {rows.length > 0 ? <div className={styles.tableWrap}><table className={`${styles.table} ${styles.diff}`}>
            <tbody>{rows.map((key) => <tr key={key}><th scope="row">{key}</th>
              {ids.map((id, index) => <td key={id} data-differs={differing(key) || undefined}>
                {show(records[index]?.config[key])}</td>)}
            </tr>)}</tbody>
          </table></div> : <p className={shared.meta}>{t('m2.noData')}</p>}
        </div>
      </div>
    </section>
    <section className={work.panel}>
      <header className={work.panelHeader}><h2>{t('experiments.metrics')}</h2></header>
      <div className={work.panelBody} style={{ display: 'grid', gap: 'var(--space-3)' }}>
        <ChartControls view={view} onChange={setView} />
        {allKeys.length === 0 && keys.every((result) => result.data) && <p className={shared.meta}>{t('experiments.noMetrics')}</p>}
        {groupKeys(allKeys).map(([group, members]) => <div key={group} className={styles.group}>
          {group && <h3>{group}</h3>}
          <div className={styles.charts}>{members.map((key) => <MetricChart key={key} title={key}
            log={view.log} smoothing={view.smoothing} series={seriesFor(key)} />)}</div>
        </div>)}
      </div>
    </section>
  </div>
}
