import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazyRouteComponent, Link, useSearch } from '@tanstack/react-router'
import { BellRing, CheckCheck, ChevronDown, CircleAlert, CircleCheck, Clock3, FlaskConical, Inbox, ListChecks, MessageCircleQuestion, Settings2, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import type { components } from '../../api/schema'
import { useAction } from '../../ui/use-action'
import { ActionError, formatTime, QueryStatus } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { workspaceFeatures } from '../auth/features'
import { useViewer } from '../auth/viewer'
import { useWorkbench } from '../workbench/layout'
import { botsQuery, m2Key } from '../workbench/queries'
import { Actions } from './actions'
import { Settings } from './settings'
import styles from './inbox.module.css'

type Schema = components['schemas']
type Notice = Schema['Notice']
const views = ['inbox', 'unread', 'later', 'digest'] as const
type View = (typeof views)[number]
const priority = ['urgent', 'high', 'normal', 'low']
const icons = {
  'task.done': CircleCheck, 'task.failed': CircleAlert, 'task.waiting': BellRing,
  'message.question': MessageCircleQuestion, 'approval.requested': ShieldCheck, 'memory.question': ListChecks,
  'digest.ready': Inbox, 'trigger.disabled': ShieldCheck, 'workflow.notice': ListChecks, 'research.notice': FlaskConical, 'connector.tools_changed': ListChecks, 'learning.exam.due': ListChecks, 'review.done': ListChecks, 'review.redone': ListChecks, 'review.redo_failed': ListChecks, 'learning.plan.ready': ListChecks,
}

function Destination({ row }: { row: Notice }) {
  const { t } = useTranslation()
  const { task_id, conversation_id, message_id, question_id } = row.source
  return <>
    {task_id && <Link to="/tasks" search={{ focus: task_id }}>{t('inbox.open')}</Link>}
    {conversation_id && (message_id || row.kind === 'task.waiting') &&
      <Link to="/c/$conversationId" params={{ conversationId: conversation_id }} search={{ focus: message_id ?? undefined }}>
        {t('inbox.chat')}
      </Link>}
    {question_id && <Link to="/memory" search={{ view: 'review' }}>{t('inbox.review')}</Link>}
  </>
}

function Digest({ body }: { body: string }) {
  const { t, i18n } = useTranslation()
  const zone = useViewer().profile.time_zone ?? undefined
  try {
    const row: Schema['mantle__substrate__channels_protocol__Summary'] = JSON.parse(body)
    if (![row.completed, row.failed, row.questions, row.requests, row.tokens].every(Number.isSafeInteger)) return null
    return <p className={styles.noticeBody}>
      {formatTime(row.since, i18n.language, zone)} – {formatTime(row.until, i18n.language, zone)}<br />
      {t('channels.digest', { completed: row.completed, failed: row.failed, questions: row.questions, requests: row.requests, tokens: row.tokens })}
    </p>
  } catch { return null }
}

export function Entry({ row, view, label, user }: { row: Notice; view: View; label: string; user: string }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const zone = profile.time_zone ?? undefined
  const query = useQueryClient()
  const state = useAction()
  const [open, expand] = useState(false)
  const [handled, finish] = useState(false)
  const Icon = icons[row.kind]
  function change(action: Schema['UpdateNotice']['action']) {
    void state.action(async () => {
      const snoozed_until = action === 'snooze' ? new Date(Date.now() + 3_600_000).toISOString() : undefined
      requireOk(await api.PATCH('/v1/notifications/{notification_id}', {
        params: { path: { notification_id: row.id } }, body: { action, snoozed_until },
      }))
      await query.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
    })
  }
  function handledAction() {
    finish(true)
    expand(false)
    void query.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
  }
  return <article className={styles.entry} data-priority={row.priority} data-unread={!row.read_at || undefined}>
    <div className={styles.icon}><Icon size={19} /></div>
    <div className={styles.content}>
      <div className={styles.summary}>
        <h3>{!row.read_at && <span className={styles.dot} role="img" aria-label={t('inbox.new')} />}
          {row.kind === 'approval.requested' && row.title === 'Bot approval needed'
            ? t('inbox.botApproval') : t(`inbox.kind.${row.kind.replace(/\./g, '_')}`)}
        </h3>
        <time dateTime={row.updated_at}>{formatTime(row.updated_at, i18n.language, zone)}</time>
      </div>
      {row.kind === 'digest.ready' && <Digest body={row.body} />}
      {row.kind === 'connector.tools_changed' && <p className={styles.noticeBody}>{t('inbox.connectorReview')}</p>}
      {(row.kind === 'workflow.notice' || row.kind === 'research.notice' || row.kind === 'trigger.disabled') && row.body &&
        <p className={styles.noticeBody}>{row.body}</p>}
      <div className={styles.meta}>
        <span>{label}</span>
        {row.count > 1 && <span className={styles.count}>{t('inbox.merged', { count: row.count })}</span>}
        {view === 'later' && row.snoozed_until && <span>{t('inbox.until', { time: formatTime(row.snoozed_until, i18n.language, zone) })}</span>}
      </div>
      <div className={styles.actions}>
        {['message.question', 'approval.requested', 'memory.question'].includes(row.kind) && !handled && <button aria-expanded={open} className={styles.review}
          onClick={() => expand(!open)}>{t(open ? 'inbox.close' : 'inbox.act')} <ChevronDown size={14} /></button>}
        {handled && <span role="status">{t('inbox.handled')}</span>}
        <Destination row={row} />
        {row.kind === 'digest.ready' && <><Link to="/tasks">{t('m2.tasks')}</Link><Link to="/usage">{t('m2.usage')}</Link></>}
        <button disabled={state.busy} onClick={() => change(row.read_at ? 'unread' : 'read')}>
          {t(row.read_at ? 'inbox.markUnread' : 'inbox.read')}
        </button>
        <button disabled={state.busy} onClick={() => change(view === 'later' ? 'resume' : 'snooze')}>
          <Clock3 size={14} />{t(view === 'later' ? 'inbox.resume' : 'inbox.snooze')}
        </button>
      </div>
      <ActionError error={state.error} />
      {open && <div className={styles.detail}><Actions user={user} id={row.id} done={handledAction} /></div>}
    </div>
  </article>
}

const Manage = lazyRouteComponent(() => import('../manage/hub'), 'InboxTools')

export function InboxRoute() {
  const { tab } = useSearch({ from: '/workspace/m2/inbox' })
  return tab ? <Manage key={tab} /> : <InboxPage />
}

export function useNoticeFeed(user: string, view: View) {
  return useInfiniteQuery({
    queryKey: [...m2Key(user), 'inbox', 'list', view], retry: false, refetchInterval: 30_000,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam: cursor, signal }) => responseData(await api.GET('/v1/notifications', {
      params: { query: { view, cursor, limit: 30 } }, signal,
    })),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
}

export function InboxPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { openTool } = useWorkbench()
  const { t } = useTranslation()
  const { profile } = useViewer()
  const user = profile.user_id
  const query = useQueryClient()
  const [settings, showSettings] = useState(false)
  const [view, switchTo] = useState<View>('inbox')
  const [source, groupBySource] = useState(false)
  const state = useAction()
  const bots = useQuery(botsQuery(user))
  const features = useQuery(workspaceFeatures)
  const feed = useNoticeFeed(user, view)
  const count = feed.data?.pages[0]?.unread_count
  const rows = [...new Map(feed.data?.pages.flatMap((page) => page.items.map((item) => [item.id, item] as const))).values()]
  const unread = rows.filter((item) => !item.read_at).map((item) => item.id)
  function sourceName(row: Notice) {
    const name = bots.data?.find((bot) => bot.id === row.source.bot_id)?.name
    if (name) return name
    if (row.source.bot_id) return t('inbox.bot') + ' · ' + row.source.bot_id.slice(-8)
    if (row.kind === 'digest.ready') return 'Mantle'
    if (row.source.workflow_step_id) return t('inbox.workflow')
    if (row.source.trigger_id) return t('inbox.trigger')
    if (row.source.question_id) return t('inbox.memory')
    if (row.source.approval_id) return t('inbox.device')
    return t(row.source.message_id ? 'inbox.conversation' : 'inbox.task')
  }
  const groups = new Map<string, Notice[]>()
  for (const row of rows) {
    const group = source ? row.source.bot_id ?? sourceName(row) : row.priority
    const list = groups.get(group) ?? []
    list.push(row)
    groups.set(group, list)
  }
  const keys = source ? [...groups.keys()] : priority.filter((p) => groups.has(p))
  async function readLoaded() {
    try {
      for (let start = 0; start < unread.length; start += 100) {
        requireOk(await api.POST('/v1/notifications/read', { body: { ids: unread.slice(start, start + 100) } }))
      }
    } finally {
      await query.invalidateQueries({ queryKey: [...m2Key(user), 'inbox'] })
    }
  }
  return <section className={styles.inbox} aria-labelledby="inbox-title">
    <div className={styles.heading}>
      <div><h1 id="inbox-title">{t('inbox.title')}</h1>
        {count !== undefined && <span role="status">{count ? t('inbox.unread', { count }) : t('inbox.allRead')}</span>}
      </div>
      <div>
      {features.data?.layouts && features.data.approvals && (embedded
        ? <button className={shared.button} title={t('channels.title')} aria-label={t('channels.title')} onClick={() => openTool({ view: 'channels' })}><BellRing size={16} /></button>
        : <Link className={shared.button} title={t('channels.title')} aria-label={t('channels.title')} to="/inbox" search={{ tab: 'channels' }}><BellRing size={16} /></Link>)}
      {features.data?.approvals && <Link className={shared.button} title={t('inbox.approvals')} aria-label={t('inbox.approvals')} to="/approvals"><ShieldCheck size={16} /></Link>}
      <button className={shared.button} onClick={() => showSettings(true)} aria-haspopup="dialog" title={t('inbox.settings')} aria-label={t('inbox.settings')}>
        <Settings2 size={16} />
      </button>
      </div>
    </div>
    <div className={styles.tabs}>
      {views.map((tab) => <button key={tab} aria-pressed={tab === view}
        onClick={() => { switchTo(tab); state.setError(null) }}>{t(`inbox.view.${tab}`)}</button>)}
    <div className={styles.toolbar}>
      <select aria-label={t('inbox.group')} value={source ? 'source' : 'priority'}
        onChange={(e) => groupBySource(e.target.value === 'source')}>
        <option value="priority">{t('inbox.byPriority')}</option>
        <option value="source">{t('inbox.bySource')}</option>
      </select>
      {unread.length > 0 && view !== 'later' && <button className={styles.textButton} disabled={state.busy}
        onClick={() => void state.action(readLoaded)}><CheckCheck size={16} />{t('inbox.readPage')}</button>}
    </div>
    </div>
    {(view === 'digest' || view === 'later') && <p className={shared.meta}>{t(view === 'later' ? 'inbox.laterHint' : 'inbox.digestHint')}</p>}
    <ActionError error={state.error} />
    <QueryStatus {...feed} />
    {feed.isError && <button className={shared.button} onClick={() => void feed.refetch()}>{t('inbox.retry')}</button>}
    {!rows.length && feed.isSuccess && <div className={styles.empty}><Inbox size={34} /><p>{t(`inbox.empty.${view}`)}</p></div>}
    {keys.map((key) => {
      const section = groups.get(key)
      if (!section?.[0]) return null
      return <section key={key} className={styles.group}>
        <h2>{source ? sourceName(section[0]) : t(`inbox.priority.${key}`)} <span>{section.length}</span></h2>
        <div className={styles.list}>
          {section.map((row) => <Entry key={row.id} row={row} view={view} user={user}
            label={source ? t(`inbox.priority.${row.priority}`) : sourceName(row)} />)}
        </div>
      </section>
    })}
    {feed.hasNextPage && <button className={shared.button} disabled={feed.isFetching}
      onClick={() => void feed.fetchNextPage()}>{t('inbox.more')}</button>}
    {settings && <Settings user={user} close={() => showSettings(false)} />}
  </section>
}
