import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Download, Play, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v7 as uuidv7 } from 'uuid'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { Confirm } from './actions'
import { formatDate, memoryKey, scopeName, useMemoryAction } from './data'
import type { Scope } from './data'
import styles from './memory.module.css'

type Run = components['schemas']['EvaluationStatus']
type Case = components['schemas']['EvaluationCase']

export function CaseEditor({ user, memory }: { user: string; memory: string }) {
  const { t } = useTranslation()
  const [text, setText] = useState('')
  const previous = useRef<{ query: string; key: string } | null>(null)
  const state = useMemoryAction(user)
  return <details className={styles.caseEditor}>
    <summary>{t('memory.eval.add')}</summary>
    <form className={shared.form} onSubmit={(event) => {
      event.preventDefault()
      const query = text.trim()
      if (previous.current?.query !== query) previous.current = { query, key: uuidv7() }
      const key = previous.current.key
      state.run(async () => requireOk(await api.POST('/v1/evals/cases', {
        body: { memory_id: memory, query }, headers: { 'Idempotency-Key': key },
      })), () => {
        previous.current = null
        setText('')
      })
    }}>
      <label>{t('memory.eval.prompt')}
        <textarea maxLength={2000} rows={2} required disabled={state.busy} value={text}
          onChange={(event) => setText(event.target.value)} />
      </label>
      <div className={styles.actions}>
        <button className={shared.button} disabled={state.busy || !text.trim()}>{t('memory.eval.save')}</button>
        {!text && state.notice && <small role="status">{t('memory.eval.saved')}</small>}
      </div>
      <ActionError error={state.error} />
    </form>
  </details>
}

async function readCases(user: string, before: string | null, signal: AbortSignal) {
  const page = responseData(await api.GET('/v1/evals/cases', {
    params: { query: { before, limit: 100 } }, signal,
  }))
  if (page.owner_id !== user) throw new Error('Session changed')
  return page
}

// Start a fresh read so removed cases are never exported from the query cache.
async function downloadCases(user: string, signal: AbortSignal) {
  const items: Case[] = []
  let before: string | null = null
  do {
    const page = await readCases(user, before, signal)
    items.push(...page.items)
    before = page.before
  } while (before)
  signal.throwIfAborted()
  const file = new Blob([JSON.stringify(items, null, 2)], { type: 'application/json' })
  const link = document.createElement('a')
  link.download = 'mantle-personal-cases.json'
  link.href = URL.createObjectURL(file)
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

function Result({ run }: { run: Run }) {
  const { i18n, t } = useTranslation()
  const { hits, positive, false_hits, negative, independent = 0, independent_hits = 0 } = run.metrics
  const ready = independent >= 100
  const passed = independent_hits * 5 >= independent * 4
  const rate = new Intl.NumberFormat(i18n.language, { style: 'percent', maximumFractionDigits: 1 })
  return <li className={styles.score}>
    <div>{t(`memory.eval.${run.trigger}`)}<br /><small>{formatDate(run.started_at, i18n.language)}</small></div>
    {!run.ended_at ? <span role="status">{t(run.delayed ? 'memory.eval.delayed' : 'memory.eval.pending')}</span> : <>
      <div><small>{t('memory.eval.recall')}</small>
        <strong>{positive ? rate.format(hits / positive) : '—'}</strong>
        {positive > 0 && <span>{hits} / {positive}</span>}
      </div>
      <div><small>{t('memory.eval.falseHits')}</small>
        <strong>{negative ? rate.format(false_hits / negative) : '—'}</strong>
        {negative > 0 && <span>{false_hits} / {negative}</span>}
      </div>
      {independent > 0 && <div className={styles.manualScore}>
        <span>{t('memory.eval.independent', { total: independent, rate: rate.format(independent_hits / independent) })}</span>
        <span>{ready
          ? t(passed ? 'memory.eval.met' : 'memory.eval.below')
          : t('memory.eval.remaining', { remaining: 100 - independent })}</span>
      </div>}
    </>}
  </li>
}

function Signals({ user }: { user: string }) {
  const { t, i18n } = useTranslation()
  const signals = useQuery({
    queryKey: [...memoryKey(user), 'signals'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/evals/signals', { signal })),
    gcTime: 0,
  })
  const data = signals.data
  const numbers = new Intl.NumberFormat(i18n.language)
  const percent = new Intl.NumberFormat(i18n.language, { style: 'percent', maximumFractionDigits: 1 })
  return <section className={styles.question}>
    <h2>{t('memory.eval.online')}</h2>
    <QueryStatus {...signals} />
    {signals.isError && <button className={shared.button} onClick={() => void signals.refetch()}>{t('retry')}</button>}
    {data && !signals.isError && <dl className={styles.signals}>
      <div>
        <dt>{t('memory.eval.wrongRate')}</dt>
        <dd>{data.uses ? percent.format(data.wrong / data.uses) : '—'}</dd>
        <dd><small>{t('memory.eval.used', { wrong: data.wrong, uses: data.uses })}</small></dd>
      </div>
      <div>
        <dt>{t('memory.eval.daily')}</dt>
        <dd>{numbers.format(data.questions_median)}</dd>
        <dd><small>{t('memory.eval.asked', { total: data.questions })}</small></dd>
      </div>
      <div>
        <dt>{t('memory.eval.tokens')}</dt>
        <dd>{data.tokens_median === null ? '—' : numbers.format(data.tokens_median)}</dd>
        <dd><small>{t('memory.eval.contexts', { total: data.contexts,
          latest: data.tokens_latest === null ? '—' : numbers.format(data.tokens_latest) })}</small></dd>
      </div>
    </dl>}
  </section>
}

export function EvaluationPanel({ user, scopes }: { user: string; scopes: Scope[] }) {
  const { t, i18n } = useTranslation()
  const state = useMemoryAction(user)
  const download = useRef<AbortController | null>(null)
  const runKey = useRef<string | null>(null)
  useEffect(() => () => download.current?.abort(), [])
  const cases = useInfiniteQuery({
    queryKey: [...memoryKey(user), 'cases'],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) => readCases(user, pageParam, signal),
    getNextPageParam: (last) => last.before,
    gcTime: 0,
  })
  const runs = useQuery({
    queryKey: [...memoryKey(user), 'runs'],
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/evals/runs', { signal })),
    refetchInterval: ({ state }) => {
      const current = state.data?.[0]
      if (state.status === 'error' || current?.delayed) return false
      return current && !current.ended_at ? 3000 : 30_000
    },
    gcTime: 0,
  })
  const rows = cases.data?.pages.flatMap((page) => page.items) ?? []
  const history = runs.data ?? []
  const latest = history[0]
  return <div className={styles.queue}>
    <section className={styles.question}>
      <div className={styles.spread}>
        <h2>{t('memory.eval.title')}</h2>
        <button className={shared.primary} disabled={state.busy || !rows.length || cases.isError || runs.isError
          || runs.isPending || !!(latest && !latest.ended_at && !latest.delayed)}
          onClick={() => state.run(async () => {
            runKey.current ??= uuidv7()
            requireOk(await api.POST('/v1/evals/runs', {
              body: { suite: 'personal' }, headers: { 'Idempotency-Key': runKey.current },
            }))
            runKey.current = null
          })}><Play />{t('memory.eval.run')}</button>
      </div>
      <p>{t('memory.eval.hint')}</p>
      <QueryStatus {...runs} />
      <ActionError error={state.error} />
      {runs.isSuccess && (latest ? <>
        <ol className={styles.results}><Result run={latest} /></ol>
        {latest.delayed && <button className={shared.button} disabled={runs.isFetching}
          onClick={() => void runs.refetch()}>{t('memory.eval.refresh')}</button>}
        {history.length > 1 && <details>
          <summary>{t('memory.eval.history')}</summary>
          <ol className={styles.results}>{history.slice(1).map((run) => <Result key={run.id} run={run} />)}</ol>
        </details>}
      </> : <p className={styles.muted}>{t('memory.eval.noRuns')}</p>)}
    </section>
    <Signals user={user} />
    <section className={styles.question}>
      <div className={styles.spread}>
        <h2>{t('memory.eval.cases')}</h2>
        {!!rows.length && !cases.isError && <Confirm user={user} label={t('memory.eval.export')}
          description={t('memory.eval.exportHint')} work={async () => {
            download.current = new AbortController()
            await downloadCases(user, download.current.signal)
          }}><Download /></Confirm>}
      </div>
      <QueryStatus {...cases} />
      {cases.isSuccess && !rows.length && <p>{t('memory.eval.empty')}</p>}
      {(!cases.isError || cases.isFetchNextPageError) && rows.map((item) =>
        <article key={item.id} className={styles.case}>
          <div>
            <small>{t(`memory.eval.${item.created_from}`)} · {scopeName(item.scope_id, scopes)} · {formatDate(item.created_at, i18n.language)}</small>
            <p>{item.query}</p>
          </div>
          <Confirm user={user} label={t('memory.eval.remove')} description={t('memory.eval.removeHint')} danger
            work={async () => requireOk(await api.DELETE('/v1/evals/cases/{case_id}', {
              params: { path: { case_id: item.id } },
            }))}><Trash2 /></Confirm>
        </article>)}
      {cases.hasNextPage && <button className={styles.more} disabled={cases.isFetching}
        onClick={() => void cases.fetchNextPage()}>{t(cases.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
    </section>
    {(cases.isError || runs.isError) && <button className={shared.button}
      onClick={() => { void cases.refetch(); void runs.refetch() }}>{t('retry')}</button>}
  </div>
}
