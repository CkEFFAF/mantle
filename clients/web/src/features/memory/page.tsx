import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { Upload, ChartColumn, BookOpen, CheckCheck, CalendarDays, Plus, Search, RotateCcw, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ActionError, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { botsQuery, projectOptions } from '../workbench/queries'
import { Confirm, Editor } from './actions'
import { answer, feedback, formatDate, kinds, memoryList, questionsQuery, scopeName, statuses, tiers, undoWeekly, useMemoryAction } from './data'
import type { Filters, Memory, Question, Scope } from './data'
import { Evidence, MemoryDetail } from './detail'
import { EvaluationPanel } from './evaluations'
import { WeeklySetting } from './weekly'
import styles from './memory.module.css'

function Review({ user, question }: { user: string; question: Question }) {
  const { t, i18n } = useTranslation()
  const state = useMemoryAction(user)
  const client = useQueryClient()
  return <article className={styles.question}>
    <div className={styles.spread}>
      <h2>{t('m2.chat.memoryQuestion')}</h2>
      <small>{formatDate(question.created_at, i18n.language)}</small>
    </div>
    <dl className={styles.comparison}>
      <div><dt>{t('m2.chat.memoryExisting')}</dt><dd>{question.existing_text}</dd></div>
      <div><dt>{t('m2.chat.memoryProposed')}</dt><dd>{question.proposed_text ?? t('m2.chat.memoryExpire')}</dd></div>
    </dl>
    {question.episode_id && <Evidence user={user} episode={question.episode_id} />}
    <div className={styles.actions}>
      <button className={shared.primary} disabled={state.busy}
        onClick={() => state.run(() => answer(user, question, 'use_new', client))}>{t('m2.chat.memoryUseNew')}</button>
      <button className={shared.button} disabled={state.busy}
        onClick={() => state.run(() => answer(user, question, 'keep_old', client))}>{t('m2.chat.memoryKeepOld')}</button>
      {question.action !== 'expire' && <button className={shared.button} disabled={state.busy}
        onClick={() => state.run(() => answer(user, question, 'keep_both', client))}>{t('m2.chat.memoryKeepBoth')}</button>}
    </div>
    <ActionError error={state.error} />
  </article>
}

function MemoryRow({ user, row, selected, onSelect, scopes, weekly }: {
  user: string; row: Memory; selected: boolean; onSelect: () => void; scopes: Scope[]; weekly: boolean
}) {
  const { t, i18n } = useTranslation()
  return <li data-selected={selected}>
    <button className={styles.entry} aria-pressed={selected} onClick={onSelect}>
      <span className={styles.spread}>
        <span className={styles.tier} data-tier={row.tier}>{t(`memory.tier.${row.tier}`)}</span>
        <small>{formatDate(weekly ? row.created_at : row.updated_at, i18n.language, true)}</small>
      </span>
      <span className={styles.excerpt}>{row.status === 'deleted' ? t('memory.removed') : row.content}</span>
      <small>{t(`memory.kind.${row.kind}`)} · {scopeName(row.scope_id, scopes)}
        {row.trust === 'untrusted' && <> · {t('memory.trust.untrusted')}</>}</small>
    </button>
    {weekly && <div className={styles.quick}>
      <Confirm user={user} label={t('memory.undo.change')} description={t('memory.undoHint.change')}
        work={() => undoWeekly(row)}><RotateCcw /></Confirm>
      <Confirm user={user} label={t('memory.wrong')} description={t('memory.wrongHint')}
        work={() => feedback(row, 'wrong')} danger />
    </div>}
  </li>
}

function Browser({ user, scopes, filters, edit }: {
  user: string; scopes: Scope[]; filters: Filters; edit: (item: Memory) => void
}) {
  const { t } = useTranslation()
  const [selected, select] = useState<string | null>(null)
  const result = useInfiniteQuery(memoryList(user, filters))
  const rows = result.data?.pages.flatMap((page) => page.items) ?? []
  const explicit = rows.find((item) => item.id === selected)
  const active = explicit ?? rows[0]
  if (!active || (result.isError && !result.isFetchNextPageError)) return <div className={styles.empty}>
    <BookOpen />
    <QueryStatus {...result} />
    {result.isSuccess && <p>{t(filters.weekly ? 'memory.quietWeek' : 'memory.empty')}</p>}
    {result.isError && <button className={shared.button} onClick={() => void result.refetch()}>{t('retry')}</button>}
  </div>
  return <div className={styles.split} data-open={!!explicit}>
    <div className={styles.list}>
      <ul>
        {rows.map((row) => <MemoryRow key={`${row.id}:${row.version}`} row={row} user={user} scopes={scopes} selected={row.id === active.id}
          weekly={filters.weekly} onSelect={() => select(row.id)} />)}
      </ul>
      {result.hasNextPage && <button className={styles.more} disabled={result.isFetching}
        onClick={() => void result.fetchNextPage()}>{t(result.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
    </div>
    <MemoryDetail key={active.id} id={active.id} user={user} scopes={scopes} edit={edit} back={() => select(null)} />
  </div>
}

const views = { all: BookOpen, review: CheckCheck, weekly: CalendarDays, evaluation: ChartColumn } as const

export function MemoryPage() {
  const navigate = useNavigate({ from: '/memory' })
  const { view = 'all', focus } = useSearch({ from: '/workspace/m2/memory' })
  return <MemoryPanel focus={focus} view={view} change={(key) => void navigate({ search: key === 'all' ? {} : { view: key } })} />
}

type View = keyof typeof views

export function DockedMemory({ scope }: { scope?: string }) {
  const [view, setView] = useState<View>('all')
  return <MemoryPanel view={view} change={setView} initialScope={scope} />
}

function MemoryPanel({ view, change, initialScope, focus }: { focus?: string; view: View; change: (key: View) => void; initialScope?: string }) {
  const { t } = useTranslation()
  const user = useViewer().profile.user_id
  const projects = useQuery(projectOptions(user))
  const bots = useQuery(botsQuery(user))
  const questions = useQuery(questionsQuery(user))
  // Refreshing a result page can remove the edited row. Keep the draft and its original version alive.
  const [editor, edit] = useState<Memory | 'new' | null>(null)
  const [query, setQuery] = useState('')
  const [text, setText] = useState('')
  const [scope, setScope] = useState(initialScope ?? '')
  const [kind, setKind] = useState<Memory['kind'] | undefined>()
  const [tier, setTier] = useState<Memory['tier'] | undefined>()
  const [status, setStatus] = useState<Memory['status']>('active')
  useEffect(() => {
    const handle = setTimeout(() => setText(query.trim()), 250)
    return () => clearTimeout(handle)
  }, [query])
  const scopes = [
    { id: `user:${user}`, name: t('memory.personal') },
    ...(projects.data ?? []).map((entry) => ({ id: entry.id, name: entry.title || scopeName(entry.id, []) })),
    ...(bots.data ?? []).map((bot) => ({ id: bot.scope_id, name: bot.name })),
  ]
  const filters: Filters = view === 'weekly' ? { weekly: true, text: '', status: 'active' }
    : { weekly: false, text, kind, tier, scope: scope || null, status }
  return <section className={styles.page}>
    <header className={styles.spread}>
      <h1>{t('memory.title')}</h1>
      <div className={styles.actions}>
        <Link to="/imports" className={styles.control}><Upload />{t('imports.entry')}</Link>
        <button className={shared.primary} onClick={() => edit('new')}><Plus />{t('memory.add')}</button>
      </div>
    </header>
    <div className={styles.tabs} role="group" aria-label={t('memory.nav')}>
      {(Object.keys(views) as (keyof typeof views)[]).map((key) => {
        const Icon = views[key]
        return <button key={key} aria-pressed={view === key}
          onClick={() => change(key)}>
          <Icon />{t(`memory.views.${key}`)}
          {key === 'review' && !!questions.data?.length && <span>{questions.data.length}</span>}
        </button>
      })}
    </div>
    {!focus && view === 'all' && <div className={styles.filters}>
      <label className={styles.search}>
        <Search />
        <input aria-label={t('memory.search')} placeholder={t('memory.search')} value={query}
          maxLength={200} onChange={(event) => setQuery(event.target.value)} />
        {query && <button aria-label={t('memory.clear')} onClick={() => setQuery('')}><X /></button>}
      </label>
      <select value={scope} aria-label={t('memory.scope')} onChange={(event) => setScope(event.target.value)}>
        <option value="">{t('memory.allScopes')}</option>
        {scopes.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
      </select>
      <select value={kind ?? ''} aria-label={t('memory.category')}
        onChange={(event) => setKind(kinds.find((entry) => entry === event.target.value))}>
        <option value="">{t('memory.allKinds')}</option>
        {kinds.map((entry) => <option key={entry} value={entry}>{t(`memory.kind.${entry}`)}</option>)}
      </select>
      <select value={tier ?? ''} aria-label={t('memory.level')}
        onChange={(event) => setTier(tiers.find((entry) => entry === event.target.value))}>
        <option value="">{t('memory.allTiers')}</option>
        {tiers.map((entry) => <option key={entry} value={entry}>{t(`memory.tier.${entry}`)}</option>)}
      </select>
      <select value={status} aria-label={t('memory.status')}
        onChange={(event) => setStatus(statuses.find((entry) => entry === event.target.value) ?? 'active')}>
        {statuses.map((entry) => <option key={entry} value={entry}>{t(`memory.states.${entry}`)}</option>)}
      </select>
    </div>}
    {view === 'weekly' && <div className={styles.spread}>
      <p>{t('memory.week')}</p><WeeklySetting user={user} />
    </div>}
    {view === 'evaluation' ? <EvaluationPanel key={user} user={user} scopes={scopes} />
      : view === 'review' ? <div className={styles.queue}>
      <QueryStatus {...questions} />
      {!questions.isError && questions.data?.map((question) => <Review key={question.id} user={user} question={question} />)}
      {questions.data?.length === 0 && <div className={styles.empty}><CheckCheck /><p>{t('memory.noQuestions')}</p></div>}
    </div> : focus ? <MemoryDetail key={focus} id={focus} user={user} scopes={scopes} edit={edit} back={() => change('all')} />
      : <Browser key={JSON.stringify(filters)} user={user} scopes={scopes} filters={filters} edit={edit} />}
    {editor && <Editor user={user} item={editor === 'new' ? undefined : editor} scopes={scopes}
      scope={view === 'all' ? scope : null} close={() => edit(null)} />}
  </section>
}
