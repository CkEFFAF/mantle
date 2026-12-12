import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { QueryStatus, Section } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { Confirm } from '../memory/actions'
import { memoryKey } from '../memory/data'
import styles from './imports.module.css'

type Job = components['schemas']['ImportJob']
type Candidate = components['schemas']['ReviewKey'] & { action: 'user_edit' | 'create' }
const counts = ['conversations', 'messages', 'documents', 'memories'] as const
const metrics = [...counts, 'namespaces', 'shared_skipped', 'other_store', 'redacted', 'invalid'] as const
type Report = Record<typeof metrics[number], number> & { source_sha256: string; manual: Candidate[] }
const digest = /^[a-f0-9]{64}$/
const size = 10

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function valid(value: unknown): value is Report {
  if (!object(value) || value.format !== 'mantle-octopus-review/v1' ||
    typeof value.source_sha256 !== 'string' || !digest.test(value.source_sha256) ||
    !Array.isArray(value.manual) || value.manual.length > 250000) return false
  for (const key of metrics) {
    const count = value[key]
    if (typeof count !== 'number' || !Number.isSafeInteger(count) || count < 0) return false
  }
  if (typeof value.memories !== 'number' || value.manual.length > value.memories) return false
  const ids = new Set<string>()
  for (const entry of value.manual) {
    if (!object(entry) || (entry.action !== 'user_edit' && entry.action !== 'create') ||
      typeof entry.original_id !== 'string' || !/^atom-[0-9a-f]{64}$/.test(entry.original_id) ||
      typeof entry.content_sha256 !== 'string' || !digest.test(entry.content_sha256) ||
      ids.has(entry.original_id)) return false
    ids.add(entry.original_id)
  }
  return true
}

function Matches({ user, job, report }: { user: string; job: Job; report: Report }) {
  const { t } = useTranslation()
  const [offset, setOffset] = useState(0)
  const [saved, setSaved] = useState(false)
  const page = report.manual.slice(offset, offset + size)
  const candidates = page.map(({ original_id, content_sha256 }) => ({ original_id, content_sha256 }))
  const review = useQuery({
    queryKey: [...memoryKey(user), 'octopus', job.id, report.source_sha256, candidates],
    gcTime: 0, retry: false,
    queryFn: async ({ signal }) => responseData(await api.POST('/v1/imports/{job_id}/octopus-review', {
      signal, params: { path: { job_id: job.id } },
      body: { source_sha256: report.source_sha256, candidates },
    })),
  })
  if (review.isError) return <div role="alert">
    <p>{t('imports.reviewMismatch')}</p>
    <button className={shared.button} onClick={() => void review.refetch()}>{t('retry')}</button>
  </div>
  if (!review.isSuccess) return <QueryStatus {...review} />
  const complete = counts.every((key) => report[key] === job.preview?.totals[key])
    && (['conversations', 'messages', 'documents'] as const).every((key) => report[key] === job.stats?.[key])
    && !job.options?.since && !job.options?.until && !job.options?.exclude?.length
    && !Object.values(job.stats?.skipped ?? {}).some(Boolean)
  return <>
    <p className={shared.meta}>{t(complete ? 'imports.reviewCounts' : 'imports.reviewPartial')}</p>
    <dl className={styles.counts}>
      {(['namespaces', 'memories', 'shared_skipped', 'other_store', 'redacted', 'invalid'] as const).map((name) =>
        <div key={name}><dt>{t(`imports.source.${name}`)}</dt><dd>{report[name]}</dd></div>)}
    </dl>
    {report.namespaces > 0 && !report.memories && <p role="alert">{t('imports.noAtoms')}</p>}
    <p>{t('imports.reviewHint', { count: report.manual.length })}</p>
    {saved && <p role="status">{t('imports.reviewSaved')}</p>}
    {page.map((entry, index) => {
      const row = review.data.find((item) => item.original_id === entry.original_id)
      return <div key={entry.original_id} className={styles.candidate}>
        <small>{offset + index + 1}. {t(entry.action === 'create' ? 'imports.oldCreate' : 'imports.oldEdit')}</small>
        {row ? <>
          <p dir="auto">{row.content}</p>
          <Confirm user={user} label={t('imports.accept')} description={t('imports.acceptHint', { content: row.content })}
            work={async () => {
              requireOk(await api.PATCH('/v1/memory/{memory_id}', {
                params: { path: { memory_id: row.memory_id } }, body: { content: row.content, version: row.version },
              }))
              setSaved(true)
            }} />
        </> : <p className={shared.meta}>{t('imports.unavailable')}</p>}
      </div>
    })}
    {report.manual.length > size && <div className={shared.actions}>
      <button className={shared.button} disabled={!offset} onClick={() => { setSaved(false); setOffset(offset - size) }}>{t('imports.previous')}</button>
      <span>{Math.floor(offset / size) + 1} / {Math.ceil(report.manual.length / size)}</span>
      <button className={shared.button} disabled={offset + size >= report.manual.length} onClick={() => { setSaved(false); setOffset(offset + size) }}>{t('imports.nextPage')}</button>
    </div>}
  </>
}

export function OctopusReview({ user, job }: { user: string; job: Job }) {
  const { t } = useTranslation()
  const [report, setReport] = useState<Report>()
  const [failed, setFailed] = useState(false)
  const [reading, setReading] = useState(false)
  async function load(file?: File) {
    setFailed(false)
    setReport(undefined)
    if (!file) return
    setReading(true)
    try {
      if (file.size > 64 * 1024 * 1024) throw new Error()
      const data: unknown = JSON.parse(await file.text())
      if (!valid(data)) throw new Error()
      setReport(data)
    } catch {
      setFailed(true)
    } finally {
      setReading(false)
    }
  }
  return <Section title={t('imports.reviewTitle')}>
    <p className={shared.meta}>{t('imports.reviewIntro')}</p>
    <label className={styles.reviewFile}>
      {t('imports.reviewFile')}
      <input type="file" accept=".json,application/json" disabled={reading}
        onChange={(event) => { void load(event.target.files?.[0]); event.target.value = '' }} />
    </label>
    {reading && <p role="status">{t('loading')}</p>}
    {failed && <p role="alert">{t('imports.reviewInvalid')}</p>}
    {report && <Matches user={user} job={job} report={report} />}
  </Section>
}
