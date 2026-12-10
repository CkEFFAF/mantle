import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, getRouteApi, useNavigate } from '@tanstack/react-router'
import { ArrowLeft } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, QueryStatus, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import work from '../workbench/workbench.module.css'
import { MetricChart } from './chart'
import { compact, groupKeys } from './chart-math'
import { ChartControls, initialView, matches } from './controls'
import { StatusBadge } from './page'
import { duration, experimentQuery, experimentsKey, keysQuery, seriesQuery } from './queries'
import type { Experiment } from './queries'
import styles from './experiments.module.css'

const PER_REQUEST = 20
const route = getRouteApi('/workspace/m2/experiments/$experimentId')

export function Values({ values }: { values: Record<string, unknown> }) {
  const { t } = useTranslation()
  const entries = Object.entries(values)
  if (entries.length === 0) return <p className={shared.meta}>{t('m2.noData')}</p>
  return <dl className={styles.facts}>{entries.map(([key, value]) => <div key={key} style={{ display: 'contents' }}>
    <dt>{key}</dt><dd>{typeof value === 'number' ? compact(value) : JSON.stringify(value)}</dd>
  </div>)}</dl>
}

function Notes({ experiment }: { experiment: Experiment }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const action = useAction()
  const [text, setText] = useState(experiment.notes)
  return <div className={styles.notes}>
    <textarea aria-label={t('experiments.notes')} value={text} maxLength={10000} onChange={(event) => setText(event.target.value)} />
    <div><button type="button" className={shared.button} disabled={action.busy || text === experiment.notes}
      onClick={() => { void action.action(async () => {
        responseData(await api.PATCH('/v1/experiments/{experiment_id}', {
          params: { path: { experiment_id: experiment.id } }, body: { notes: text },
        }))
        await query.invalidateQueries({ queryKey: experimentQuery(profile.user_id, experiment.id).queryKey })
      }) }}>{t('experiments.saveNotes')}</button></div>
    <ActionError error={action.error} />
  </div>
}

/** Fetch series for many keys in requests of at most ``PER_REQUEST`` keys. */
function useSeries(id: string, keys: string[], live: boolean) {
  const { profile } = useViewer()
  const first = useQuery(seriesQuery(profile.user_id, id, keys.slice(0, PER_REQUEST), live))
  const second = useQuery(seriesQuery(profile.user_id, id, keys.slice(PER_REQUEST, PER_REQUEST * 2), live))
  const found = new Map<string, { steps: number[]; values: number[] }>()
  for (const entry of [...(first.data ?? []), ...(second.data ?? [])]) found.set(entry.key, entry)
  return { found, status: first }
}

export function ExperimentPage() {
  const { t, i18n } = useTranslation()
  const { experimentId } = route.useParams()
  const { profile } = useViewer()
  const query = useQueryClient()
  const navigate = useNavigate()
  const action = useAction()
  const [view, setView] = useState(initialView)
  const [deleting, setDeleting] = useState(false)
  const experiment = useQuery(experimentQuery(profile.user_id, experimentId))
  const live = experiment.data?.status === 'running'
  const keys = useQuery(keysQuery(profile.user_id, experimentId, live))
  const shownKeys = (keys.data ?? []).map((entry) => entry.key).filter((key) => matches(key, view.filter))
    .slice(0, PER_REQUEST * 2)
  const series = useSeries(experimentId, shownKeys, live)
  const data = experiment.data

  function setStatus(status: 'finished' | 'failed') {
    void action.action(async () => {
      responseData(await api.PATCH('/v1/experiments/{experiment_id}', {
        params: { path: { experiment_id: experimentId } }, body: { status },
      }))
      await query.invalidateQueries({ queryKey: experimentsKey(profile.user_id) })
    })
  }

  function remove() {
    void action.action(async () => {
      requireOk(await api.DELETE('/v1/experiments/{experiment_id}', { params: { path: { experiment_id: experimentId } } }))
      await query.invalidateQueries({ queryKey: experimentsKey(profile.user_id) })
      await navigate({ to: '/experiments' })
    })
  }

  return <div className={`${work.page} ${styles.root}`}>
    <Link to="/experiments" className={styles.linkButton}><ArrowLeft size={14} /> {t('experiments.back')}</Link>
    <QueryStatus {...experiment} />
    {data && <>
      <section className={work.panel}>
        <header className={work.panelHeader}>
          <h1>{data.project} / {data.name}</h1>
          <div className={work.buttonRow}>
            <StatusBadge status={data.status} />
            {live && <>
              <button type="button" className={shared.button} disabled={action.busy} onClick={() => setStatus('finished')}>
                {t('experiments.markFinished')}</button>
              <button type="button" className={shared.button} disabled={action.busy} onClick={() => setStatus('failed')}>
                {t('experiments.markFailed')}</button>
            </>}
            {!deleting ? <button type="button" className={shared.danger} onClick={() => setDeleting(true)}>{t('experiments.delete')}</button>
              : <span className={work.buttonRow} role="group" aria-label={t('experiments.confirmDelete')}>
                <span>{t('experiments.confirmDelete')}</span>
                <button type="button" className={shared.danger} disabled={action.busy} onClick={remove}>{t('experiments.confirm')}</button>
                <button type="button" className={shared.button} onClick={() => setDeleting(false)}>{t('experiments.cancel')}</button>
              </span>}
          </div>
        </header>
        <div className={`${work.panelBody} ${styles.split}`}>
          <dl className={styles.facts}>
            <dt>{t('experiments.started')}</dt><dd>{formatTime(data.created_at, i18n.language)}</dd>
            <dt>{t('experiments.duration')}</dt><dd>{duration(data.created_at, live ? null : data.finished_at ?? data.last_seen_at)}</dd>
            {data.finished_at && <><dt>{t('experiments.finishedAt')}</dt><dd>{formatTime(data.finished_at, i18n.language)}</dd></>}
            <dt>{t('experiments.lastSeen')}</dt><dd>{formatTime(data.last_seen_at, i18n.language)}</dd>
            <dt>{t('experiments.host')}</dt><dd>{data.host ?? '—'}</dd>
            {data.tags.length > 0 && <><dt>{t('experiments.tags')}</dt>
              <dd className={styles.tags}>{data.tags.map((tag) => <span key={tag} className={styles.tag}>{tag}</span>)}</dd></>}
          </dl>
          <div><h2 className={styles.chartTitle}>{t('experiments.summary')}</h2><Values values={data.summary} /></div>
          <div><h2 className={styles.chartTitle}>{t('experiments.config')}</h2><Values values={data.config} /></div>
          <div><h2 className={styles.chartTitle}>{t('experiments.notes')}</h2><Notes key={data.id} experiment={data} /></div>
        </div>
        <ActionError error={action.error} />
      </section>
      <section className={work.panel}>
        <header className={work.panelHeader}>
          <h2>{t('experiments.metrics')}</h2>
          {live && <span className={shared.meta}>{t('experiments.live')}</span>}
        </header>
        <div className={work.panelBody} style={{ display: 'grid', gap: 'var(--space-3)' }}>
          <ChartControls view={view} onChange={setView} />
          <QueryStatus {...keys} />
          {keys.data?.length === 0 && <p className={shared.meta}>{t('experiments.noMetrics')}</p>}
          {series.status.isError && <QueryStatus {...series.status} />}
          {groupKeys(shownKeys).map(([group, members]) => <div key={group} className={styles.group}>
            {group && <h3>{group}</h3>}
            <div className={styles.charts}>{members.map((key) => {
              const points = series.found.get(key)
              return <MetricChart key={key} title={key} log={view.log} smoothing={view.smoothing}
                series={points ? [{ id: key, label: key, ...points }] : []} />
            })}</div>
          </div>)}
        </div>
      </section>
    </>}
  </div>
}
