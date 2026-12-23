import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useMatch } from '@tanstack/react-router'
import { ArrowLeft, Check, ChevronDown, ExternalLink, ListChecks, Plus, RefreshCw, Search, Workflow, X } from 'lucide-react'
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
import { TaskDialog } from './create'
import { Cameo } from '../companion/animal'

const statuses = ['queued', 'running', 'waiting', 'paused', 'done', 'failed', 'cancelled'] as const
const canPause = new Set<TaskStatus>(['queued', 'running', 'waiting'])
const canCancel = new Set<TaskStatus>(['queued', 'running', 'waiting', 'paused'])

export function TaskCard({ task, bot, compact, inline }: { inline?: boolean; task: Task | components['schemas']['PanelTask']; bot?: Bot; compact?: boolean }) {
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

  return <article className={styles.card} data-inline={inline || undefined} data-compact={compact || undefined}>
    <div className={styles.heading}>
      <BotAvatar bot={bot} working={task.status === 'running'} />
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
      {!compact && !inline && <HandoffButton source={{ kind: 'task', id: task.id, name: task.title }} />}
      {!compact && <button type="button" onClick={() => setEditing(!editing)} aria-expanded={editing}>{t('m2.task.rename')}</button>}
      <button type="button" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>{t('m2.task.logs')}</button>
      {!inline && task.conversation_id && <Link to="/c/$conversationId" params={{ conversationId: task.conversation_id }}
        aria-label={conversationAction} title={conversationAction}>
        <ExternalLink size={12} />{(!compact || task.waiting_on === 'user') && conversationAction}
      </Link>}
      {!inline && task.waiting_on === 'approval' && <Link to="/approvals">{t('inbox.approvals')}</Link>}
      {!inline && task.waiting_on === 'quota' && <Link to="/usage">{t('m2.meter.limits')}</Link>}
      {!inline && task.waiting_on === 'device' && <Link to="/devices">{t('m2.device')}</Link>}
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

function TaskEmpty({ filtered, clear, create, hasBot }: {
  filtered: boolean; clear: () => void; create: () => void; hasBot: boolean
}) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  return <div className={styles.empty}>
    <div className={styles.paper} aria-hidden="true">
      <div>{[1, 2, 3].map(n => <i key={n}>{n === 1 && <Check size={10} strokeWidth={3} />}</i>)}</div>
      <span><Cameo kind="research" /></span>
    </div>
    <h2>{filtered ? t('m2.emptyFilter') : zh ? '还没有任务' : 'No tasks yet'}</h2>
    <p>{filtered ? zh ? '换个关键词，或清除筛选条件。' : 'Try a different search or clear the filters.'
      : hasBot ? zh ? '把一件事交给 Bot，在这里跟进进度和结果。' : 'Give your bot a task and follow its progress here.'
      : zh ? '先创建一位 Bot，再交给它第一件事。' : 'Create a bot to take your first task.'}</p>
    <button className={styles.primary} onClick={filtered ? clear : create}>
      {filtered ? <X size={15} /> : <Plus size={16} />}
      {filtered ? zh ? '清除筛选' : 'Clear filters' : hasBot ? zh ? '新建任务' : 'New task' : zh ? '创建 Bot' : 'Create bot'}
    </button>
  </div>
}

export function TasksPage({ initialBot = '', scope }: { initialBot?: string; scope?: string }) {
  const { t, i18n } = useTranslation()
  const zh = i18n.language.startsWith('zh')
  const { profile } = useViewer()
  const { connection } = useWorkbench()
  const bots = useQuery(botsQuery(profile.user_id))
  const features = useQuery(workspaceFeatures)
  const [bot, setBot] = useState(initialBot)
  const [status, setStatus] = useState<TaskStatus | ''>('')
  const [term, search] = useState('')
  const [composing, compose] = useState(false)
  const [created, setCreated] = useState<Task>()
  const focus = useMatch({ from: '/workspace/m2/tasks', shouldThrow: false })?.search.focus
  const single = !!focus && !scope && !initialBot
  const tasks = useQuery({ ...tasksQuery(profile.user_id, { scope, bot: bot || undefined, status: status || undefined, limit: 200 }),
    enabled: !single, refetchInterval: connection === 'live' ? false : 5_000 })
  const selected = useQuery({
    queryKey: [...m2Key(profile.user_id), 'tasks', 'focus', focus], enabled: single, retry: false, gcTime: 0,
    queryFn: async ({ signal }) => responseData(await api.GET('/v1/tasks/{task_id}', {
      params: { path: { task_id: focus ?? '' } }, signal,
    })),
  })
  if (single) return <div className={styles.board}>
    <Link to="/tasks" search={{}} className={styles.return}><ArrowLeft size={15} />{t('commands.back')}</Link>
    <QueryStatus {...selected} />
    {selected.isSuccess && selected.isFetchedAfterMount && selected.data.id === focus && <TaskCard key={focus} task={selected.data}
      bot={bots.data?.find((entry) => entry.id === selected.data.bot_id)} />}
  </div>
  const filtered = !!(status || bot || term.trim())
  const rows = (tasks.data ?? []).filter(task => task.title.toLocaleLowerCase().includes(term.trim().toLocaleLowerCase()))
  const empty = tasks.isSuccess && !rows.length && !filtered
  const reset = () => { setBot(''); setStatus(''); search('') }
  return <div className={styles.board} data-task-board="">
    <header className={styles.title}>
      <h1><ListChecks size={21} />{zh ? '任务看板' : 'Tasks'}</h1>
      {features.data?.approvals && <Link className={styles.tool} to="/automations" search={{ bot: bot || undefined }}>
        <Workflow size={15} />{t('auto.title')}</Link>}
      {!empty && <button className={styles.primary} onClick={() => compose(true)}>
        <Plus size={15} />{zh ? '新建任务' : 'New task'}</button>}
    </header>
    {created && <div role="status" className={styles.created}>
      <Check size={16} /><span>{zh ? '已创建任务' : 'Task created'} · {created.title}</span>
      <button aria-label={zh ? '关闭' : 'Close'} onClick={() => setCreated(undefined)}><X size={14} /></button>
    </div>}
    {!empty && <div className={styles.filters}>
      <label className={styles.search}>
        <Search size={15} /><input type="search" aria-label={zh ? '搜索任务' : 'Search tasks'}
          placeholder={zh ? '搜索任务' : 'Search tasks'} value={term} onChange={e => search(e.target.value)} />
      </label>
      <label><select aria-label={t('m2.bot')} value={bot} onChange={e => setBot(e.target.value)}>
        <option value="">{t('m2.task.allBots')}</option>
        {bots.data?.map(entry => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
      </select><ChevronDown size={13} /></label>
      <label><select aria-label={t('m2.task.filter')} value={status}
        onChange={e => setStatus(statuses.find(value => value === e.target.value) ?? '')}>
        <option value="">{t('m2.task.allStates')}</option>
        {statuses.map(value => <option key={value} value={value}>{t('m2.task.state.' + value)}</option>)}
      </select><ChevronDown size={13} /></label>
      <button className={styles.tool} aria-label={t('m2.refresh')} title={t('m2.refresh')}
        disabled={tasks.isFetching} onClick={() => void tasks.refetch()}><RefreshCw size={14} /></button>
    </div>}
    <QueryStatus {...tasks} />
    {tasks.isSuccess && (rows.length ? <section className={styles.rows} aria-label={t('m2.task.all')}>
      {rows.map(task => <TaskCard key={task.id} task={task} bot={bots.data?.find(b => b.id === task.bot_id)} />)}
    </section> : <TaskEmpty filtered={filtered} clear={reset} create={() => compose(true)}
      hasBot={!!bots.data?.some(b => !scope || b.projects.includes(scope))} />)}
    {composing && <TaskDialog initialBot={bot} scope={scope} onClose={() => compose(false)}
      onCreated={task => { compose(false); reset(); setCreated(task) }} />}
  </div>
}
