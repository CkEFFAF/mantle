import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { ChartNoAxesCombined, ChevronDown, Code2, KeyRound } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import work from '../workbench/workbench.module.css'
import { MAX_SERIES } from './chart'
import { compact } from './chart-math'
import { duration, experimentListQuery, experimentsKey, numericSummary, projectsQuery, statuses } from './queries'
import type { Experiment, ExperimentStatus } from './queries'
import styles from './experiments.module.css'

export function StatusBadge({ status }: { status: ExperimentStatus }) {
  const { t } = useTranslation()
  return <span className={styles.status} data-status={status}>{t(`experiments.state.${status}`)}</span>
}

/** The summary keys most experiments in view report, for table columns. */
function summaryColumns(items: Experiment[], count = 4): string[] {
  const seen = new Map<string, number>()
  for (const item of items) for (const [key] of numericSummary(item)) seen.set(key, (seen.get(key) ?? 0) + 1)
  return [...seen.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, count).map(([key]) => key)
}

export function StartHint({ project = 'vision' }: { project?: string }) {
  const { t } = useTranslation()
  const [expanded, setExpanded] = useState(false)
  const origin = typeof window === 'undefined' ? 'https://mantle.example.com' : window.location.origin
  return <div className={styles.onboard}>
    <ChartNoAxesCombined size={28} />
    <h2>{t('experiments.none')}</h2>
    <p>{t('experiments.startHint')}</p>
    <Link to="/settings/security"><KeyRound size={15} />{t('experiments.tokenLink')}</Link>
    <details onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary><Code2 size={16} />{t('experiments.start')}<ChevronDown size={15} /></summary>
      {expanded && <pre className={styles.snippet}><code>{`pip install ./packages/mantle-sdk
export MANTLE_URL=${origin}
export MANTLE_TOKEN=…

import mantle_sdk as mantle
mantle.init(project=${JSON.stringify(project)}, name="resnet50", config={"lr": 0.1})
for step in range(steps):
    mantle.log({"train/loss": loss, "val/acc": acc}, step=step)
mantle.finish()`}</code></pre>}
    </details>
  </div>
}

export function ExperimentsPage({ initialProject = '' }: { initialProject?: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const navigate = useNavigate()
  const [project, setProject] = useState(initialProject)
  const [status, setStatus] = useState<ExperimentStatus | ''>('')
  const [selected, setSelected] = useState<string[]>([])
  const projects = useQuery(projectsQuery(profile.user_id))
  const list = useInfiniteQuery(experimentListQuery(profile.user_id, project, status))
  const items = list.data?.pages.flatMap((page) => page.items) ?? []
  const columns = summaryColumns(items)
  const empty = projects.data?.length === 0

  function toggle(id: string) {
    setSelected((now) => now.includes(id) ? now.filter((entry) => entry !== id)
      : now.length >= MAX_SERIES ? now : [...now, id])
  }

  return <div className={`${work.page} ${styles.root}`}>
    <section className={work.panel}>
      <header className={work.panelHeader}>
        <h1>{t('experiments.title')}</h1>
        {items.some((item) => item.status === 'running') && <span className={shared.meta}>{t('experiments.live')}</span>}
      </header>
      {empty ? <StartHint project={initialProject || undefined} /> : <div className={work.panelBody}>
        <div className={styles.toolbar}>
          <label>{t('experiments.project')}<select value={project} onChange={(event) => setProject(event.target.value)}>
            <option value="">{t('experiments.allProjects')}</option>
            {project && !projects.data?.some((entry) => entry.project === project)
              && <option value={project}>{project}</option>}
            {projects.data?.map((entry) => <option key={entry.project} value={entry.project}>
              {entry.project} ({entry.experiments})
            </option>)}
          </select></label>
          <label>{t('experiments.status')}<select value={status}
            onChange={(event) => setStatus(event.target.value as ExperimentStatus | '')}>
            <option value="">{t('experiments.allStatuses')}</option>
            {statuses.map((value) => <option key={value} value={value}>{t(`experiments.state.${value}`)}</option>)}
          </select></label>
          <button type="button" className={shared.button} disabled={list.isFetching}
            onClick={() => { void query.invalidateQueries({ queryKey: experimentsKey(profile.user_id) }) }}>
            {t('m2.refresh')}
          </button>
          <button type="button" className={shared.primary} disabled={selected.length < 2}
            onClick={() => { void navigate({ to: '/experiments/compare/$ids', params: { ids: selected.join(',') } }) }}>
            {t('experiments.compare', { count: selected.length })}
          </button>
          {selected.length > 0 && <button type="button" className={styles.linkButton} onClick={() => setSelected([])}>
            {t('experiments.clear')}
          </button>}
        </div>
        {selected.length >= MAX_SERIES && <p className={shared.meta}>{t('experiments.maxCompare', { count: MAX_SERIES })}</p>}
        <QueryStatus {...list} />
        {list.data && items.length === 0 && <p className={shared.meta}>{t('experiments.noMatches')}</p>}
        {items.length > 0 && <div className={styles.tableWrap}><table className={styles.table}>
          <thead><tr>
            <th aria-label={t('m2.selected')} />
            <th>{t('experiments.name')}</th>
            {!project && <th>{t('experiments.project')}</th>}
            <th>{t('experiments.status')}</th>
            <th>{t('experiments.started')}</th>
            <th>{t('experiments.duration')}</th>
            {columns.map((key) => <th key={key} className={styles.numeric}>{key}</th>)}
            <th>{t('experiments.host')}</th>
          </tr></thead>
          <tbody>{items.map((item) => <tr key={item.id}>
            <td><input type="checkbox" checked={selected.includes(item.id)}
              disabled={!selected.includes(item.id) && selected.length >= MAX_SERIES}
              aria-label={t('experiments.select', { name: item.name })} onChange={() => toggle(item.id)} /></td>
            <th scope="row"><Link to="/experiments/$experimentId" params={{ experimentId: item.id }}>{item.name}</Link></th>
            {!project && <td>{item.project}</td>}
            <td><StatusBadge status={item.status} /></td>
            <td>{formatTime(item.created_at, i18n.language)}</td>
            <td>{duration(item.created_at, item.status === 'running' ? null : item.finished_at ?? item.last_seen_at)}</td>
            {columns.map((key) => {
              const value = item.summary[key]
              return <td key={key} className={styles.numeric}>{typeof value === 'number' ? compact(value) : '—'}</td>
            })}
            <td>{item.host ?? '—'}</td>
          </tr>)}</tbody>
        </table></div>}
        {list.hasNextPage && <button type="button" className={shared.button} disabled={list.isFetching}
          onClick={() => { void list.fetchNextPage() }}>{t('workspace.more')}</button>}
      </div>}
    </section>
  </div>
}
