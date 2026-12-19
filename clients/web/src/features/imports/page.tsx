import { ArchiveButton } from '../conversations/archive'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from '@tanstack/react-router'
import { ArrowLeft, Archive, ChevronRight, FileUp, LockKeyhole } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { ActionError, formatTime, Input, QueryStatus, Section } from '../../ui/workspace'
import { useAction } from '../../ui/use-action'
import shared from '../../ui/workspace.module.css'
import { useStepUp } from '../auth/step-up'
import { useViewer } from '../auth/viewer'
import { Confirm } from '../memory/actions'
import { memoryKey } from '../memory/data'
import { m2Key, projectOptions } from '../workbench/queries'
import { OctopusReview } from './octopus'
import styles from './imports.module.css'

type Schema = components['schemas']
type Job = Schema['ImportJob']
type Stats = Schema['ImportStats']
const active = (row?: Job) => !!row && ['uploaded', 'parsing', 'importing', 'sampling', 'undoing'].includes(row.status)
const importKey = (user: string) => [...m2Key(user), 'imports'] as const

function Badge({ job }: { job: Job }) {
  const { t } = useTranslation()
  return <span role="status" className={styles.badge} data-state={job.status}>{t(`imports.status.${job.status}`)}</span>
}

export function ImportHome() {
  const { t, i18n } = useTranslation()
  const user = useViewer().profile.user_id
  const [file, setFile] = useState<File | null>(null)
  const [duplicate, setDuplicate] = useState<string | null>(null)
  const confirm = useStepUp()
  const navigate = useNavigate()
  const state = useAction()
  const recent = useQuery({
    queryKey: importKey(user), gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/imports', { signal })),
    refetchInterval: ({ state }) => state.data?.some(active) ? 5000 : false,
  })
  const invalid = file !== null && (!file.size || file.size > 2 * 1024 ** 3)
  function upload(selected: File) {
    void state.action(async () => {
      const reply = await confirm(async (headers) => responseData(await api.POST('/v1/imports', {
        headers, body: { file: selected.name },
        bodySerializer: () => {
          const form = new FormData()
          form.append('file', selected, 'archive')
          return form
        },
      })), true)
      if (reply.duplicate) {
        setDuplicate(reply.job.id)
        await recent.refetch()
      } else {
        await navigate({ to: '/imports/$jobId', params: { jobId: reply.job.id } })
      }
    })
  }
  return <div className={styles.page}>
    <Link to="/memory" className={styles.back}><ArrowLeft />{t('imports.memory')}</Link>
    <div><h1>{t('imports.title')}</h1><p className={shared.meta}>{t('imports.intro')}</p></div>
    <Section title={t('imports.upload')}>
      <label className={styles.picker}>
        <FileUp />
        <strong>{file?.name ?? t('imports.browse')}</strong>
        <small>{file ? `${(file.size / 1048576).toFixed(2)} MB` : t('imports.formats')}</small>
        <input type="file" aria-label={t('imports.browse')} accept=".zip,.jsonl,.ndjson" disabled={state.busy}
          onChange={(event) => { setFile(event.target.files?.[0] ?? null); setDuplicate(null); state.setError(null) }} />
      </label>
      <p className={styles.hint}><LockKeyhole />{t('imports.privacy')}</p>
      {invalid && <p role="alert">{t('imports.limit')}</p>}
      <ActionError error={state.error} />
      {duplicate && <p role="status">{t('imports.duplicate')} <Link to="/imports/$jobId"
        params={{ jobId: duplicate }}>{t('imports.show')}</Link></p>}
      <div className={shared.actions}>
        <button disabled={!file || invalid || state.busy} onClick={() => file && upload(file)} className={shared.primary}>
          {t(state.busy ? 'imports.busy' : 'imports.next')}
        </button>
      </div>
    </Section>
    <Section title={t('imports.recent')}>
      <QueryStatus {...recent} />
      {recent.isError && <button className={shared.button} onClick={() => void recent.refetch()}>{t('retry')}</button>}
      {recent.data?.length === 0 && <p className={shared.meta}>{t('imports.empty')}</p>}
      {recent.isSuccess && <ul className={shared.list}>{recent.data.map((job) =>
        <li key={job.id}><Link to="/imports/$jobId" params={{ jobId: job.id }} className={styles.link}>
          <Archive /><span><b>{job.preview?.recipe ?? t('imports.title')}</b><br />
            <small>{formatTime(job.created_at, i18n.language)}</small></span>
          <Badge job={job} /><ChevronRight />
        </Link></li>)}</ul>}
    </Section>
  </div>
}

function Skipped({ stats }: { stats: Stats }) {
  const { t } = useTranslation()
  const skipped = stats.skipped ?? {}
  const skippedCount = Object.values(skipped).reduce((sum, count) => sum + count, 0)
  if (!skippedCount) return null
  return <details><summary>{t('imports.skipped')} · {skippedCount}</summary>
    <p>{t('imports.fields')} {skipped.unknown_fields ?? 0} · {t('imports.otherFiles')} {skipped.other_files ?? 0} · {t('imports.omitted')} {skippedCount - (skipped.unknown_fields ?? 0) - (skipped.other_files ?? 0)}</p>
  </details>
}

function Counts({ stats, preview }: { stats: Stats; preview?: boolean }) {
  const { t, i18n } = useTranslation()
  const names = ['conversations', 'messages', 'documents', 'memories', 'episodes'] as const
  return <dl className={styles.counts}>
    {names.filter((name) => !preview || name !== 'episodes').map((name) =>
      <div key={name}><dt>{t(`imports.counts.${name}`)}</dt><dd>{stats[name].toLocaleString(i18n.language)}</dd></div>)}
  </dl>
}

function Setup({ job, user, changed }: { job: Job; user: string; changed: (job: Job) => void }) {
  const { t, i18n } = useTranslation()
  const client = useQueryClient()
  const projects = useQuery(projectOptions(user))
  const [mapping, map] = useState<Record<string, string>>({})
  const [exclude, excludeRows] = useState<string[]>([])
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const state = useAction()
  const preview = job.preview
  const invalid = !!since && !!until && since >= until
  if (!preview) return null

  function submit(sample: boolean) {
    void state.action(async () => {
      const body = { version: job.version, ...(job.options ?? {
        projects: Object.fromEntries(Object.entries(mapping).filter(([, value]) => value)),
        exclude, since: since ? new Date(since).toISOString() : null, until: until ? new Date(until).toISOString() : null,
      }) }
      const request = { params: { path: { job_id: job.id } }, body }
      const next = sample ? responseData(await api.POST('/v1/imports/{job_id}/sample', request))
        : responseData(await api.POST('/v1/imports/{job_id}/confirm', request))
      changed(next)
    })
  }
  return <Section title={t('imports.mapping')}>
    {job.options ? <p>{t('imports.sampled')}</p> : <>
      <p className={shared.meta}>{t('imports.instructions')}</p>
      {preview.projects.length > 0 && <QueryStatus {...projects} />}
      {preview.projects.map((source) => <label className={shared.field} key={source}>{t('imports.project')} · {source}
        <select value={Object.hasOwn(mapping, source) ? mapping[source] : ''} disabled={state.busy}
          onChange={(event) => map({ ...mapping, [source]: event.target.value })}>
          <option value="">{t('imports.personal')}</option>
          {projects.data?.map((row) => <option key={row.id} value={row.id}>{row.title || row.id}</option>)}
        </select>
      </label>)}
      <fieldset className={styles.range}>
        <legend>{t('imports.dates')}</legend>
        <Input label={t('imports.since')} type="date" value={since} onChange={(e) => setSince(e.target.value)} />
        <Input label={t('imports.until')} type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
      </fieldset>
      {invalid && <p role="alert">{t('imports.badDates')}</p>}
      {preview.sample.length > 0 && <div className={styles.samples}>
        <h3>{t('imports.sampleList')}</h3>
        {preview.sample.map((row) => <label key={row.original_id}>
          <input type="checkbox" disabled={state.busy} checked={!exclude.includes(row.original_id)}
            onChange={(e) => excludeRows(e.target.checked ? exclude.filter((key) => key !== row.original_id) : [...exclude, row.original_id])} />
          <span>{row.title}<small>{formatTime(row.at, i18n.language)} · {t('imports.messages', { count: row.messages })}</small></span>
        </label>)}
      </div>}
      {preview.sample.length > 0 && <p className={shared.meta}>{t('imports.warning')}</p>}
    </>}
    <ActionError error={state.error} />
    {!!state.error && <button className={shared.button} onClick={() =>
      void client.invalidateQueries({ queryKey: [...importKey(user), job.id] })}>{t('imports.refresh')}</button>}
    <div className={shared.actions}>
      {!job.options && !!preview.totals.conversations && <button className={shared.button} disabled={state.busy || invalid}
        onClick={() => submit(true)}>{t('imports.sample')}</button>}
      <button className={shared.primary} disabled={state.busy || invalid}
        onClick={() => submit(false)}>{t(job.options ? 'imports.resume' : 'imports.confirm')}</button>
    </div>
  </Section>
}

export function ImportDetail() {
  const { jobId } = useParams({ from: '/workspace/m2/imports/$jobId' })
  const { t, i18n } = useTranslation()
  const user = useViewer().profile.user_id
  const client = useQueryClient()
  const key = [...importKey(user), jobId]
  const result = useQuery({
    queryKey: key, gcTime: 0, retry: false,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/imports/{job_id}', {
      signal, params: { path: { job_id: jobId } },
    })),
    refetchInterval: ({ state }) => active(state.data) ? 2000 : false,
  })
  const job = result.isSuccess ? result.data : undefined
  const preview = job?.preview
  const retryRemoval = job?.status === 'undoing' && result.dataUpdatedAt - Date.parse(job.updated_at) > 1800000
  function changed(next: Job) {
    client.setQueryData(key, next)
    void client.invalidateQueries({ queryKey: memoryKey(user) })
  }
  async function control(remove: boolean) {
    if (!job) return
    const params = { path: { job_id: job.id }, query: { version: job.version } }
    try {
      changed(remove ? responseData(await api.DELETE('/v1/imports/{job_id}/data', { params }))
        : responseData(await api.POST('/v1/imports/{job_id}/cancel', { params })))
    } catch (error) {
      await result.refetch()
      throw error
    }
  }
  return <div className={styles.page}>
    <Link to="/imports" className={styles.back}><ArrowLeft />{t('imports.back')}</Link>
    <QueryStatus {...result} />
    {result.isError && <button className={shared.button} onClick={() => void result.refetch()}>{t('retry')}</button>}
    {job && <>
      <header className={shared.heading}><h1>{t('imports.title')}</h1><Badge job={job} /></header>
      {job.status === 'failed' && <p role="alert">{t(`imports.reason.${job.error_code}`, { defaultValue: t('imports.failed') })}</p>}
      {preview && job.status === 'preview' && <Section title={t('imports.preview')}>
        <div className={shared.row}><strong>{preview.recipe}</strong>
          <small>{formatTime(preview.first, i18n.language)} – {formatTime(preview.last, i18n.language)}</small></div>
        <Counts stats={preview.totals} preview />
        <p className={shared.meta}>{t('imports.estimate', { minutes: Math.ceil(preview.estimated_seconds / 60) })}</p>
        <Skipped stats={preview.totals} />
      </Section>}
      {job.stats && (job.options || job.status !== 'preview') && job.status !== 'undone' &&
        <Section title={t(active(job) ? 'imports.progress' : 'imports.history')}>
          {active(job) && <progress aria-label={t('imports.progress')} className={styles.progress} />}
          <Counts stats={job.stats} />
          {job.status !== 'preview' && <Skipped stats={job.stats} />}
          {job.stats.extractive > 0 && <p className={shared.meta}>{t('imports.extractive')}</p>}
        </Section>}
      {job.status === 'done' && preview?.recipe === 'octopus' &&
        <OctopusReview key={user + job.id} job={job} user={user} />}
      {job.status === 'preview' && <Setup key={job.version} job={job} user={user} changed={changed} />}
      <div className={shared.actions}>
        {job.status === 'done' && !!job.stats?.conversations && <ArchiveButton labelled />}
        <Link className={styles.back} to="/memory">{t('imports.memory')}</Link>
        {['uploaded', 'parsing', 'preview', 'sampling', 'importing'].includes(job.status) &&
          <Confirm user={user} label={t('imports.stop')} description={t('imports.stopHint')} work={() => control(false)} />}
        {(retryRemoval || ['done', 'failed', 'cancelled'].includes(job.status) || (job.status === 'preview' && job.options)) &&
          <Confirm user={user} label={t(retryRemoval ? 'imports.retryRemoval' : 'imports.remove')} description={t('imports.removeHint')} work={() => control(true)} danger />}
      </div>
    </>}
  </div>
}
