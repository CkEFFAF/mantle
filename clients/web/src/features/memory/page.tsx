import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import type { UseQueryResult } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Upload, ChevronDown, FolderOpen, List, Network, ChartColumn, BookOpen, CheckCheck, CalendarDays, History,
  Plus, Search, Settings2, ShieldCheck, RotateCcw, User, Users, X } from 'lucide-react'
import type { ReactNode } from 'react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { BotAvatar } from '../workbench/layout'
import { Confirm, Editor } from './actions'
import { feedback, formatDate, groupMembers, kinds, memoryGroups, memoryList, questionsQuery, scopeName, statuses, tiers, undoWeekly } from './data'
import type { Filters, Memory, Question, Scope } from './data'
import { Review } from './review'
import { MemoryDetail } from './detail'
import { EvaluationPanel } from './evaluations'
import { MemoryHistory } from './history'
import { AuditLog, MemoryPolicy } from './governance'
import { ProtectedMemory } from './protected'
import { WeeklySetting } from './weekly'
import styles from './memory.module.css'

function MemoryRow({ user, row, selected, onSelect, scopes, weekly }: {
  user: string; row: Memory; selected: boolean; onSelect: () => void; scopes: Scope[]; weekly: boolean
}) {
  const { t, i18n } = useTranslation()
  return <li data-selected={selected} data-status={row.status}>
    <button className={styles.entry} aria-pressed={selected} onClick={onSelect}>
      <span className={styles.spread}>
        <span className={styles.tier} data-tier={row.tier}>{t(`memory.tier.${row.tier}`)}</span>
        <small>{formatDate(weekly ? row.created_at : row.updated_at, i18n.language, true)}</small>
      </span>
      <span className={styles.excerpt}>{row.status === 'deleted' ? t('memory.removed') : row.content}</span>
      <small>{t(`memory.kind.${row.kind}`)} · {scopeName(row.scope_id, scopes)}
        {row.status !== 'active' && <> · {t('memory.states.' + row.status)}</>}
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

function Browser({ user, scopes, filters, edit, tree, controls, readOnly }: {
  tree?: boolean; controls?: ReactNode; readOnly?: boolean
  user: string; scopes: Scope[]; filters: Filters; edit: (item: Memory) => void
}) {
  const { t } = useTranslation()
  const [selected, select] = useState<string | null | undefined>()
  const result = useInfiniteQuery(memoryList(user, filters))
  const rows = result.data?.pages.flatMap((page) => page.items) ?? []
  const explicit = rows.find((item) => item.id === selected)
  const active = selected === null ? undefined : explicit ?? rows[0]
  const grouped = new Map<string, Memory[]>()
  for (const row of rows) {
    const key = tree && !filters.weekly ? row.kind : ''
    if (!grouped.has(key)) grouped.set(key, [])
    grouped.get(key)?.push(row)
  }
  return <div className={styles.browse} data-filters={!!controls} data-open={!!explicit}>
    {controls && result.isSuccess && <div className={styles.breakdown}>
      {tiers.map(tier => <span key={tier}><b>{rows.filter(row => row.tier === tier).length}</b>{t('memory.tier.' + tier)}</span>)}
      <small>{t(result.hasNextPage ? 'memory.matchesPartial' : 'memory.matches', { count: rows.length })}</small>
    </div>}
    {controls}
    <div className={styles.split} data-open={!!explicit}>
      {rows.length === 0 || (result.isError && !result.isFetchNextPageError) ? <div className={styles.empty}>
        <BookOpen /><QueryStatus {...result} />
        {result.isSuccess && <p>{t(filters.weekly ? 'memory.quietWeek' : 'memory.empty')}</p>}
        {result.isError && <button className={shared.button} onClick={() => void result.refetch()}>{t('retry')}</button>}
      </div> : <>
        <div className={styles.list}>
          {!controls && <p className={styles.matches}>{t(result.hasNextPage ? 'memory.matchesPartial' : 'memory.matches', { count: rows.length })}</p>}
          {Array.from(grouped, ([key, items]) => {
            const list = <ul key={key}>
              {items.map(row => <MemoryRow key={`${row.id}:${row.version}`} row={row} user={user} scopes={scopes}
                selected={row.id === active?.id} weekly={filters.weekly} onSelect={() => select(row.id)} />)}
            </ul>
            return key ? <details key={key} open className={styles.topic}>
              <summary><ChevronDown />{t('memory.kind.' + key)}</summary>
              {list}
            </details> : list
          })}
          {result.hasNextPage && <button className={styles.more} disabled={result.isFetching}
            onClick={() => void result.fetchNextPage()}>{t(result.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
        </div>
        {active ? <MemoryDetail key={active.id} id={active.id} user={user} scopes={scopes} edit={edit} readOnly={readOnly} back={() => select(null)} />
          : <div className={styles.empty}><BookOpen /><p>{t('memory.selectMemory')}</p></div>}
      </>}
    </div>
  </div>
}

const views = { all: BookOpen, review: CheckCheck, shared: Users, maintenance: History, audit: ShieldCheck, settings: Settings2 } as const

export type View = keyof typeof views | 'weekly' | 'evaluation'

function SharedSpaces({ user, scopes, scope, choose, edit }: {
  user: string; scopes: Scope[]; scope: string; choose: (scope: string) => void; edit: (item: Memory) => void
}) {
  const { t } = useTranslation()
  const groups = useQuery(memoryGroups(user))
  const projects = scopes.filter(row => row.members)
  const spaces = groups.data?.items ?? []
  const group = spaces.find(row => row.scope_id === scope)
  const project = projects.find(row => row.id === scope)
  const members = useQuery(groupMembers(user, group))
  return <div className={styles.queue}>
    <div className={styles.spaces} role="group" aria-label={t('memory.views.shared')}>
      {projects.map(row => <button type="button" key={row.id} aria-pressed={scope === row.id} onClick={() => choose(row.id)}>
        <FolderOpen /><b>{row.name}</b><small>{t('memory.projectBots', { count: row.members?.length ?? 0 })}</small>
      </button>)}
      {spaces.map(row => <button type="button" key={row.id} aria-pressed={scope === row.scope_id} onClick={() => choose(row.scope_id)}>
        <Users /><b>{row.name}</b><small>{t('memory.groupRole.' + row.role)}</small>
      </button>)}
    </div>
    <QueryStatus {...groups} />
    {!group && !project && (groups.isSuccess || projects.length > 0) && <div className={styles.empty}>
      <Users /><p>{t(projects.length || spaces.length ? 'memory.selectSpace' : 'memory.noSpaces')}</p>
    </div>}
    {project && <>
      <section className={styles.question}>
        <h2>{project.name}</h2>
        {project.members?.length ? <ul className={styles.members}>{project.members.map(bot => <li key={bot.id}>
          <BotAvatar bot={bot} /><span>{bot.name}</span>
        </li>)}</ul> : <p className={styles.muted}>{t('memory.projectEmpty')}</p>}
      </section>
      <Browser key={project.id} user={user} scopes={scopes} edit={edit} filters={{ text: '', status: 'active', weekly: false, scope: project.id }} />
    </>}
    {group && <>
      <section className={styles.question}>
        <h2>{group.name}</h2>
        <QueryStatus {...members} />
        {members.data && <ul className={styles.members}>{members.data.map(member => <li key={member.user_id}>
          <User /><span>{member.username}</span><small>{t('memory.groupRole.' + member.role)}</small>
        </li>)}</ul>}
      </section>
      <Browser key={group.id} user={user} scopes={[...scopes, { id: group.scope_id, name: group.name }]} edit={edit} readOnly
        filters={{ text: '', status: 'active', weekly: false, scope: group.scope_id }} />
    </>}
  </div>
}

function ReviewQueue({ user, show, questions }: {
  user: string; show: (id: string) => void; questions: UseQueryResult<Question[]>
}) {
  const { t } = useTranslation()
  const pending = useInfiniteQuery(memoryList(user, { text: '', status: 'active', tier: 'tentative', weekly: false }))
  const rows = pending.data?.pages.flatMap(page => page.items) ?? []
  return <div className={styles.queue}>
    <section className={styles.queue}>
      <h2>{t('memory.conflicts')}</h2>
      <QueryStatus {...questions} />
      {!questions.isError && questions.data?.map(question => <Review key={question.id} user={user} question={question} />)}
      {questions.data?.length === 0 && <div className={styles.empty}><CheckCheck /><p>{t('memory.noQuestions')}</p></div>}
    </section>
    <section className={styles.question}>
      <h2>{t('memory.tentativeTitle')}</h2>
      <QueryStatus {...pending} isError={pending.isError && !pending.isFetchNextPageError} />
      {pending.isSuccess && !rows.length && <p className={styles.muted}>{t('memory.noTentative')}</p>}
      {rows.map(row => <article className={styles.candidate} key={row.id}>
        <div><span className={styles.tier} data-tier={row.tier}>{t('memory.tier.' + row.tier)}</span><p>{row.content}</p></div>
        <button type="button" className={styles.control} onClick={() => show(row.id)}>{t('memory.reviewItem')}</button>
      </article>)}
      {pending.hasNextPage && <button className={styles.more} disabled={pending.isFetching}
        onClick={() => void pending.fetchNextPage()}>{t(pending.isFetchNextPageError ? 'retry' : 'memory.more')}</button>}
    </section>
  </div>
}

export default function MemoryPanel({ view, change, scope, focus, scopes, choose }: {
  focus?: string; view: View; change: (key: View) => void; scope: string; scopes: Scope[]; choose: (scope: string) => void
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const user = useViewer().profile.user_id
  const entry = scopes.find(item => item.id === scope)
  const [tree, toggle] = useState(false)
  const questions = useQuery(questionsQuery(user))
  // A refresh can remove the edited row while its original version is still in use.
  const [editor, edit] = useState<Memory | 'new' | null>(null)
  const [openedItem, showItem] = useState<string>()
  const [query, setQuery] = useState('')
  const [text, setText] = useState('')
  const [kind, setKind] = useState<Memory['kind'] | undefined>()
  const [tier, setTier] = useState<Memory['tier'] | undefined>()
  const [status, setStatus] = useState<Memory['status']>('active')
  useEffect(() => {
    const handle = setTimeout(() => setText(query.trim()), 250)
    return () => clearTimeout(handle)
  }, [query])
  const browse = view === 'all' && !focus
  const opened = focus ?? (view === 'review' || view === 'audit' || view === 'maintenance' ? openedItem : undefined)
  const selectView = (next: View) => {
    showItem(undefined)
    change(next)
  }
  const filters: Filters = view === 'weekly' ? { weekly: true, text: '', status: 'active' }
    : { weekly: false, text, kind, tier, scope: entry?.id ?? null, status }
  const controls = <aside className={styles.filters} aria-label={t('memory.filters')}>
    <div className={styles.search}>
      <Search />
      <input aria-label={t('memory.search')} placeholder={t('memory.search')} value={query}
        maxLength={200} onChange={event => setQuery(event.target.value)} />
      {query && <button type="button" aria-label={t('memory.clear')} onClick={() => setQuery('')}><X /></button>}
    </div>
    <label>{t('memory.scope')}<select aria-label={t('memory.scope')} value={entry?.id ?? ''} onChange={event => choose(event.target.value)}>
      <option value="">{t('memory.allScopes')}</option>
      {scopes.filter(row => !row.bot && !row.members).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      <optgroup label={t('memory.projectScopes')}>
        {scopes.filter(row => row.members).map(row => <option key={row.id} value={row.id}>{row.name} · {zh ? '项目' : 'Project'}</option>)}
      </optgroup>
      <optgroup label={t('memory.privateBot')}>
        {scopes.filter(row => row.bot).map(row => <option key={row.id} value={row.id}>{row.name} · Bot</option>)}
      </optgroup>
    </select></label>
    <label>{t('memory.level')}<select aria-label={t('memory.level')} value={tier ?? ''}
      onChange={event => setTier(tiers.find(value => value === event.target.value))}>
      <option value="">{t('memory.allTiers')}</option>
      {tiers.map(value => <option key={value} value={value}>{t('memory.tier.' + value)}</option>)}
    </select></label>
    <label>{t('memory.category')}<select aria-label={t('memory.category')} value={kind ?? ''}
      onChange={event => setKind(kinds.find(value => value === event.target.value))}>
      <option value="">{t('memory.allKinds')}</option>
      {kinds.map(value => <option key={value} value={value}>{t('memory.kind.' + value)}</option>)}
    </select></label>
    <label>{t('memory.status')}<select aria-label={t('memory.status')} value={status}
      onChange={event => setStatus(statuses.find(value => value === event.target.value) ?? 'active')}>
      {statuses.map(value => <option key={value} value={value}>{t('memory.states.' + value)}</option>)}
    </select></label>
    <div className={styles.segment}>
      <button type="button" aria-pressed={!tree} onClick={() => toggle(false)}><List />{zh ? '列表' : 'List'}</button>
      <button type="button" aria-pressed={tree} onClick={() => toggle(true)}><Network />{zh ? '主题' : 'Topics'}</button>
    </div>
  </aside>
  return <section className={styles.page}>
    <header className={styles.spread}>
      <div className={styles.identity}>
        {entry?.bot && browse ? <BotAvatar bot={entry.bot} /> : <BookOpen />}
        <div><h1>{t('memory.nav')}</h1><p className={styles.muted}>{t('memory.intro')}</p></div>
      </div>
      <div className={styles.actions}>
        <ProtectedMemory key={user} user={user} />
        <Link to="/imports" className={styles.control}><Upload />{t('imports.entry')}</Link>
        {(view !== 'shared' || entry?.members) && <button className={shared.primary} onClick={() => edit('new')}>
          <Plus />{t('memory.add')}
        </button>}
      </div>
    </header>
    <div className={styles.views}>
      <div className={styles.tabs} role="group" aria-label={t('memory.nav')}>
        {(Object.keys(views) as (keyof typeof views)[]).map(key => {
          const Icon = views[key]
          return <button key={key} aria-pressed={view === key} aria-label={key === 'all' ? t('memory.browseAll') : key === 'settings' ? t('memory.nav') + ' ' + t('memory.views.settings') : undefined}
            onClick={() => selectView(key)}>
            <Icon />{t('memory.views.' + key)}
            {key === 'review' && !!questions.data?.length && <span>{questions.data.length}{questions.data.length === 50 && '+'}</span>}
          </button>
        })}
      </div>
      <div className={styles.secondaryViews} role="group" aria-label={t('memory.tools')}>
        <button type="button" className={styles.control} aria-pressed={view === 'weekly'} onClick={() => selectView('weekly')}>
          <CalendarDays />{t('memory.views.weekly')}
        </button>
        <button type="button" className={styles.control} aria-pressed={view === 'evaluation'} onClick={() => selectView('evaluation')}>
          <ChartColumn />{t('memory.views.evaluation')}
        </button>
      </div>
    </div>
    {opened ? <MemoryDetail key={opened} id={opened} user={user} scopes={scopes} edit={edit}
      back={() => focus ? selectView('all') : showItem(undefined)} />
      : view === 'all' ? <Browser key="browse" controls={controls} tree={tree} user={user} scopes={scopes} filters={filters} edit={edit} />
      : view === 'review' ? <ReviewQueue questions={questions} user={user} show={showItem} />
      : view === 'shared' ? <SharedSpaces user={user} scopes={scopes} scope={scope} choose={choose} edit={edit} />
      : view === 'maintenance' ? <MemoryHistory user={user} scope={entry?.id ?? ''} scopes={scopes}
        maintenance show={showItem} choose={choose} />
      : view === 'audit' ? <AuditLog user={user} scope={entry?.id ?? ''} scopes={scopes} show={showItem} choose={choose} />
      : view === 'settings' ? <section className={styles.question}>
        <MemoryPolicy key={user} user={user} />
        <h2>{t('memory.reminders')}</h2>
        <WeeklySetting user={user} />
        <h2>{t('memory.level')}</h2>
        <dl className={styles.rules}>{tiers.map(value => <div key={value}>
          <dt className={styles.tier} data-tier={value}>{t('memory.tier.' + value)}</dt>
          <dd>{t('memory.tierHint.' + value)}</dd>
        </div>)}</dl>
      </section>
      : view === 'evaluation' ? <EvaluationPanel key={user} user={user} scopes={scopes} />
      : <>
        <div className={styles.spread}><p>{t('memory.week')}</p><WeeklySetting user={user} /></div>
        <Browser key="weekly" user={user} scopes={scopes} filters={filters} edit={edit} />
      </>}
    {editor && <Editor user={user} item={editor === 'new' ? undefined : editor} scopes={scopes}
      scope={browse || view === 'shared' ? entry?.id : null} close={() => edit(null)} />}
  </section>
}
