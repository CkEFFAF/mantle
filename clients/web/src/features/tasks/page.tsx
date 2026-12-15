import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useMatch } from '@tanstack/react-router'
import { ExternalLink } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '../../api/schema'
import { workspaceFeatures } from '../auth/features'
import { api } from '../../api/client'
import { requireOk, responseData } from '../../api/result'
import { useAction } from '../../ui/use-action'
import { ActionError, Input, QueryStatus, formatTime } from '../../ui/workspace'
import shared from '../../ui/workspace.module.css'
import { useViewer } from '../auth/viewer'
import { BotAvatar, useWorkbench } from '../workbench/layout'
import { botsQuery, m2Key, runsQuery, tasksQuery } from '../workbench/queries'
import type { Bot, Task, TaskFilter, TaskStatus } from '../workbench/queries'
import work from '../workbench/workbench.module.css'
import { HandoffButton } from '../continuity/button'
import styles from './tasks.module.css'
import { LateResults } from './late-results'

const statuses = ['queued', 'running', 'waiting', 'paused', 'done', 'failed', 'cancelled'] as const
const canPause = new Set<TaskStatus>(['queued', 'running', 'waiting'])
const canCancel = new Set<TaskStatus>(['queued', 'running', 'waiting', 'paused'])

export function TaskCard({ task, bot, compact }: { task: Task | components['schemas']['PanelTask']; bot?: Bot; compact?: boolean }) {
  const { t, i18n } = useTranslation()
  const { profile } = useViewer()
  const query = useQueryClient()
  const [expanded, setExpanded] = useState(false)
  const [editing, setEditing] = useState(false)
  const [cancel, setCancel] = useState(false)
  const action = useAction()
  const runs = useQuery({ ...runsQuery(profile.user_id, task.id), enabled: expanded })
  const path = { task_id: task.id }
  const progress = typeof task.progress.percent === 'number' ? Math.min(100, Math.max(0, task.progress.percent)) : null
  const stage = typeof task.progress.stage === 'string' ? task.progress.stage : null
  const conversationAction = t(task.waiting_on === 'user' ? 'm2.task.answer' : 'm2.task.open')

  function refresh() {
    void query.invalidateQueries({ queryKey: [...m2Key(profile.user_id), 'tasks'] })
    void query.invalidateQueries({ queryKey: [...m2Key(profile.user_id), 'sidebar', task.bot_id] })
    void query.invalidateQueries({ queryKey: runsQuery(profile.user_id, task.id).queryKey })
  }

  function control(kind: 'pause' | 'resume' | 'cancel') {
    const routes = {
      pause: '/v1/tasks/{task_id}/pause',
      resume: '/v1/tasks/{task_id}/resume',
      cancel: '/v1/tasks/{task_id}/cancel',
    } as const
    void action.action(async () => {
      requireOk(await api.POST(routes[kind], { params: { path } }))
      setCancel(false)
      refresh()
    })
  }

  function rename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const title = String(new FormData(event.currentTarget).get('title') ?? '').trim()
    if (!title) return
    void action.action(async () => {
      responseData(await api.PATCH('/v1/tasks/{task_id}', {
        params: { path }, body: { title, version: task.version },
      }))
      setEditing(false)
      refresh()
    })
  }

  return <article className={styles.card} data-compact={compact || undefined}>
    <div className={styles.heading}>
      <BotAvatar bot={bot} />
      <div className={styles.identity}>
        <h3>{task.title}</h3>
        {'model' in task && (task.device || task.model) && <p>{[task.device, task.model].filter(Boolean).join(' · ')}</p>}
        {(bot || stage) && <p>{[bot?.name, stage && t(`m2.task.stage.${stage}`, { defaultValue: stage })].filter(Boolean).join(' · ')}</p>}
      </div>
      <span className={styles.status} data-status={task.status}>{t(`m2.task.state.${task.status}`)}</span>
    </div>
    {task.waiting_reason && <p className={styles.reason}>{task.waiting_reason}</p>}
    {progress !== null && <div className={styles.progress}>
      <progress value={progress} max={100} aria-label={task.title} /><span>{progress}%</span>
    </div>}
    {!compact && 'description' in task && task.description && <p className={styles.description}>{task.description}</p>}
    <div className={styles.actions}>
      {canPause.has(task.status) && <button type="button" onClick={() => control('pause')} disabled={action.busy}>{t('m2.task.pause')}</button>}
      {task.status === 'paused' && <button type="button" onClick={() => control('resume')} disabled={action.busy}>{t('m2.task.resume')}</button>}
      {canCancel.has(task.status) && <button type="button" onClick={() => setCancel(!cancel)} disabled={action.busy}
        aria-expanded={cancel}>{t('m2.task.cancel')}</button>}
      {!compact && <HandoffButton source={{ kind: 'task', id: task.id, name: task.title }} />}
      {!compact && <button type="button" onClick={() => setEditing(!editing)} aria-expanded={editing}>{t('m2.task.rename')}</button>}
      <button type="button" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>{t('m2.task.logs')}</button>
      {task.conversation_id && <Link to="/c/$conversationId" params={{ conversationId: task.conversation_id }}
        aria-label={conversationAction} title={conversationAction}>
        <ExternalLink size={12} />{(!compact || task.waiting_on === 'user') && conversationAction}
      </Link>}
      {task.waiting_on === 'approval' && <Link to="/approvals">{t('inbox.approvals')}</Link>}
      {task.waiting_on === 'quota' && <Link to="/usage">{t('m2.meter.limits')}</Link>}
      {task.waiting_on === 'device' && <Link to="/devices">{t('m2.device')}</Link>}
    </div>
    {cancel && <div className={styles.confirm}>
      <span>{t('m2.task.confirmCancel')}</span>
      <button type="button" className={shared.button} disabled={action.busy}
        onClick={() => control('cancel')}>{t('m2.task.confirmAction')}</button>
    </div>}
    {editing && <form className={shared.form} onSubmit={rename}>
      <Input label={t('m2.title')} name="title" defaultValue={task.title} maxLength={200} required />
      <button className={shared.primary} disabled={action.busy}>{t('m2.save')}</button>
    </form>}
    <ActionError error={action.error} />
    {expanded && <div className={styles.runs}>
      <QueryStatus {...runs} />
      {runs.data?.length === 0 && <p className={work.meta}>{t('m2.task.noRuns')}</p>}
      {runs.data?.map((run) => <div className={styles.run} key={run.id}>
        <strong>{t('m2.task.attempt', { number: run.attempt })} · {t(`m2.task.state.${run.status}`)}</strong>
        <small>{formatTime(run.started_at, i18n.language)}</small>
        {run.summary && <p>{run.summary}</p>}
        {run.device_id && <LateResults runId={run.id} />}
        {run.error_code && <p className={work.meta}>{run.error_code}</p>}
        {run.status === 'running' && <button type="button" className={shared.button} disabled={action.busy} onClick={() => {
          void action.action(async () => {
            requireOk(await api.POST('/v1/runs/{run_id}/interrupt', { params: { path: { run_id: run.id } } }))
            refresh()
          })
        }}>{t('m2.task.interrupt')}</button>}
      </div>)}
    </div>}
  </article>
}

export function TaskPanel({ filter = {}, compact = false }: { filter?: TaskFilter; compact?: boolean }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const { connection } = useWorkbench()
  const tasks = useQuery({ ...tasksQuery(profile.user_id, filter), refetchInterval: connection === 'live' ? false : 5_000 })
  const bots = useQuery(botsQuery(profile.user_id))
  const active = tasks.data?.filter((task) => canCancel.has(task.status)) ?? []
  const finished = tasks.data?.filter((task) => !canCancel.has(task.status)) ?? []
  const rows = compact ? [...active, ...finished].slice(0, 8) : tasks.data
  return <section className={work.panel}>
    <header className={work.panelHeader}>
      <h2>{t(compact ? 'm2.task.background' : 'm2.task.all')}</h2>
      {compact && <Link to="/tasks">{t('m2.task.all')}</Link>}
    </header>
    <div className={styles.list}>
      <QueryStatus {...tasks} />
      {rows?.length === 0 && <p className={work.empty}>{t(filter.bot || filter.status ? 'm2.emptyFilter' : 'm2.task.noTasks')}</p>}
      {rows?.map((task) => <TaskCard key={task.id} compact={compact} task={task}
        bot={bots.data?.find((bot) => bot.id === task.bot_id)} />)}
    </div>
  </section>
}

export function TasksPage({ initialBot = '', scope }: { initialBot?: string; scope?: string }) {
  const { t } = useTranslation()
  const { profile } = useViewer()
  const bots = useQuery(botsQuery(profile.user_id))
  const features = useQuery(workspaceFeatures)
  const [bot, setBot] = useState(initialBot)
  const [status, setStatus] = useState<TaskStatus | ''>('')
  const focus = useMatch({ from: '/workspace/m2/tasks', shouldThrow: false })?.search.focus
  const selected = useQuery({
    queryKey: [...m2Key(profile.user_id), 'tasks', 'focus', focus], enabled: !!focus, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/tasks/{task_id}', {
      params: { path: { task_id: focus ?? '' } }, signal,
    })),
  })
  if (focus && !scope && !initialBot) return <div className={work.page}>
    <Link to="/tasks" search={{}} className={shared.button}>{t('commands.back')}</Link>
    <QueryStatus {...selected} />
    {selected.isSuccess && selected.isFetchedAfterMount && selected.data.id === focus && <TaskCard key={focus} task={selected.data}
      bot={bots.data?.find((entry) => entry.id === selected.data.bot_id)} />}
  </div>
  return <div className={work.page}>
    <div className={work.buttonRow}>
      {features.data?.approvals && <Link className={shared.button} to="/automations" search={{ bot: bot || undefined }}>{t('auto.title')}</Link>}
      <label className={shared.field}>{t('m2.bot')}<select value={bot} onChange={(event) => setBot(event.target.value)}>
        <option value="">{t('m2.task.allBots')}</option>
        {bots.data?.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
      </select></label>
      <label className={shared.field}>{t('m2.task.filter')}<select value={status}
        onChange={(event) => setStatus(statuses.find((value) => value === event.target.value) ?? '')}>
        <option value="">{t('m2.task.allStates')}</option>
        {statuses.map((value) => <option key={value} value={value}>{t(`m2.task.state.${value}`)}</option>)}
      </select></label>
    </div>
    <TaskPanel filter={{ scope, bot: bot || undefined, status: status || undefined, limit: 200 }} />
  </div>
}
